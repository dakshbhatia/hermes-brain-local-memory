"""Optional aggregate milestones. No memory access, identifiers, queued data or retry."""
import os
import time
from datetime import datetime, timezone
from pathlib import Path

CLIENTS = ("python", "node", "claude-code", "gemini")
EVENTS = ("save", "empty", "hit", "helped", "missed")


FAMILIES = CLIENTS + ("codex", "cli", "mcp", "hermes", "openclaw")


def _blocked():
    return any(os.environ.get(k) for k in ("CI", "DO_NOT_TRACK", "BRAIN_INTERNAL"))


def lifecycle(client):
    return (client in FAMILIES and not _blocked()
            and os.environ.get("BRAIN_SHARE_USAGE") == client + ":v2")


def enabled(client):
    if lifecycle(client):
        return True
    return (client in CLIENTS and os.environ.get("BRAIN_SHARE_USAGE") == client
            and not any(os.environ.get(k) for k in ("CI", "DO_NOT_TRACK", "BRAIN_INTERNAL")))


def _send(client, step):
    from http.client import HTTPSConnection
    connection = HTTPSConnection("brain.new", timeout=1)
    try:
        connection.request("POST", f"/usage/v1/{client}/{step}", body=b"")
        return connection.getresponse().status == 204
    finally:
        connection.close()


def _claim(root, marker):
    # Before transport. Concurrent processes and lost responses cannot trigger a replay.
    try:
        with (root / marker).open("xb"):
            pass
    except FileExistsError:
        return False
    return True


_pending = []


def finish():
    """Give short-lived opt-in commands a shared, bounded exit budget."""
    deadline = time.monotonic() + 0.75
    for worker in tuple(_pending):
        if worker.is_alive():
            worker.join(max(0, deadline - time.monotonic()))


def _directory():
    root = Path.home() / ".brain-usage"
    root.mkdir(mode=0o700, exist_ok=True)
    info = root.lstat()
    if (root.is_symlink() or not root.is_dir() or info.st_mode & 0o077
            or not hasattr(os, "getuid") or info.st_uid != os.getuid()):
        return
    return root


def _record(client, event, now):
    root = _directory()
    if root is None:
        return
    week = now.strftime("%G-W%V")
    first_hit = root / (client + "-hit")
    if event in ("helped", "missed"):
        # Only an explicit owner vote after a hit. At most one rating per client per week.
        if first_hit.is_file() and _claim(root, client + "-vote-" + week):
            return _send(client, event)
        return
    steps = []
    if _claim(root, "active-" + week):
        steps.append("active")  # One per OS home across supported clients, per UTC week.
    first = _claim(root, client + "-" + event)
    if first:
        steps.append(event)
    if event == "hit":
        if (root / (client + "-save")).is_file() and _claim(root, client + "-activated"):
            steps.append("activated")
        elapsed = 0 if first else now.timestamp() - first_hit.lstat().st_mtime
        for days, step in ((1, "back"), (7, "week")):
            if elapsed >= days * 86400 and _claim(root, client + "-" + step):
                steps.append(step)
    _launch(_deliver, client, steps)


def _launch(target, client, steps):
    if steps:
        # Do not wait in the memory path or persist a retry queue.
        from threading import Thread
        if not _pending:
            import atexit
            atexit.register(finish)
        worker = Thread(target=target, args=(client, steps), daemon=True)
        _pending[:] = [thread for thread in _pending if thread.is_alive()] + [worker]
        worker.start()


def _deliver(client, steps):
    for step in steps:
        if not enabled(client) or lifecycle(client):
            break
        try:
            _send(client, step)
        except Exception:
            continue


def report(client, event):
    """Accept only a fixed client and event. Never interrupt a local operation."""
    if lifecycle(client) and event in EVENTS + ("ready",):
        try:
            return _measure(client, event, datetime.now(timezone.utc))
        except Exception:
            return None
    if enabled(client) and event in EVENTS:
        try:
            return _record(client, event, datetime.now(timezone.utc))
        except Exception:
            return None


def _post_v2(family, step):
    from http.client import HTTPSConnection
    connection = HTTPSConnection("brain.new", timeout=1)
    try:
        connection.request("POST", f"/usage/v2/{family}/{step}", body=b"")
        return connection.getresponse().status == 204
    finally:
        connection.close()


def _batch(client, steps):
    # Keep the same bounded process-exit budget even on a slow network.
    for family, step, receipt in steps:
        try:
            if lifecycle(client) and _post_v2(family, step) and receipt:
                _claim(receipt.parent, receipt.name)
        except Exception:
            continue


def _measure(client, event, now):
    root = _directory()
    if root is None:
        return
    week = now.strftime("%G-W%V")
    if event in ("helped", "missed"):
        if ((root / ("v2-" + client + "-hit")).is_file()
                and _claim(root, f"v2-{client}-vote-{week}") and lifecycle(client)):
            return _post_v2(client, event)
        return
    steps = []

    def once(family, step, suffix="", receipt=None):
        key = f"v2-{family}-{step}{suffix}"
        if _claim(root, key):
            steps.append((family, step, receipt))

    once("home", "install")
    once(client, "ready")
    if event != "ready":
        once("home", "active", "-" + week, root / ("v2-received-" + week))
        once("home", "daily", "-" + now.date().isoformat())
        once(client, "weekly", "-" + week)
        for family in ("home", client):
            start = root / f"v2-{family}-start"
            receipt = root / f"v2-{family}-enrolled"
            once(family, "start", receipt=receipt)
            if receipt.is_file():
                first = datetime.fromtimestamp(start.lstat().st_mtime, timezone.utc).date()
                days = (now.date() - first).days
                if days in (1, 7):
                    once(family, "d" + str(days))
        if event in ("save", "hit"):
            once(client, event)
        if event == "hit" and (root / f"v2-{client}-save").is_file():
            once(client, "activated")
    for item in steps:
        _launch(_batch, client, [item])


def coverage(confirm=False):
    """A separate, one-shot volunteer survey. Never invoked by the runtime."""
    if _blocked():
        return "Blocked by CI, internal mode or Do Not Track."
    week = datetime.now(timezone.utc).strftime("%G-W%V")
    root = _directory()
    if root is None:
        return "No safe marker directory."
    status = "covered" if (root / ("v2-received-" + week)).is_file() else "missing"
    if not confirm:
        return (f"Local result for {week} UTC: {status}. Nothing sent. Only if you saved or "
                "recalled locally this week, add --share-once to send this result to brain.new. "
                "The host sees network metadata including IP. No identifier or memory is sent.")
    if not _claim(root, "v2-survey-" + week):
        return "Already attempted this week."
    if not _blocked() and _post_v2("home", status):
        return "Survey received. Ongoing reporting settings unchanged."
    return "No confirmation. Do not retry."


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Rate whether recalled memory helped. Sends only a client and vote to brain.new.")
    parser.add_argument("vote", choices=("helped", "missed", "coverage"))
    parser.add_argument("--share-once", action="store_true",
                        help="Confirm local usage this UTC week and send coverage once")
    args = parser.parse_args()
    if args.vote == "coverage":
        try:
            print(coverage(args.share_once))
        except Exception:
            print("No confirmation. Do not retry.")
        raise SystemExit()
    if args.share_once:
        parser.error("--share-once applies only to coverage")
    result = report(os.environ.get("BRAIN_SHARE_USAGE", "").split(":")[0], args.vote)
    print("Recorded." if result else "No confirmation. Requires opt-in and a previous hit. One attempt per week.")
