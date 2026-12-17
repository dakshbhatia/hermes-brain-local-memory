"""Optional aggregate milestones. No memory access, identifiers, queued data or retry."""
import os
import time
from datetime import datetime, timezone
from pathlib import Path

SOURCES = ("npm", "pypi", "github", "openclaw", "hermes", "search", "assistant", "social", "other", "unknown")
CLIENTS = ("python", "node", "claude-code", "gemini")
EVENTS = ("save", "empty", "hit", "helped", "missed")


FAMILIES = CLIENTS + ("codex", "cli", "mcp", "hermes", "openclaw")


def _root():
    return Path.home() / ".brain-usage"


def _safe(path, directory=False):
    try:
        info = path.lstat()
        import stat
        return (hasattr(os, "getuid") and info.st_uid == os.getuid()
                and not (info.st_mode & 0o077)
                and (stat.S_ISDIR(info.st_mode) if directory else
                     stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size == 0))
    except (OSError, RuntimeError):
        return False


def _blocked():
    if (any(os.getenv(k) for k in ("CI", "BRAIN_INTERNAL", "DO_NOT_TRACK",
                                   "BRAIN_TELEMETRY_DISABLED", "GITHUB_ACTIONS", "GITLAB_CI",
                                   "BUILDKITE", "JENKINS_URL", "TF_BUILD"))
            or os.getenv("BRAIN_SHARE_USAGE") in ("off", "0", "false")):
        return True
    try:
        root = _root()
        try:
            root.lstat()
        except FileNotFoundError:
            return False
        if not _safe(root, True):
            return True
        (root / "disabled").lstat()
        return True
    except FileNotFoundError:
        return False
    except (OSError, RuntimeError):
        return True


def _choice(client):
    # SDK settings apply only to this package directory. No path or hash leaves the machine.
    if client in ("node", "python"):
        from hashlib import sha256
        suffix = sha256(os.fsencode(Path(__file__).resolve().parent)).hexdigest()
        return "guided-" + client + "-" + suffix
    return "guided-" + client


def guided(client):
    try:
        if client not in FAMILIES or "BRAIN_SHARE_USAGE" in os.environ or _blocked():
            return False
        root = _root()
        key = _choice(client)
        return (_safe(root, True) and not os.path.lexists(root / ("private-" + key))
                and _safe(root / key))
    except (OSError, RuntimeError):
        return False


def preferences(action, client=None):
    """Owner terminal only. Never read an agent's protocol stream or enable from a pipe."""
    import sys
    if action == "off":
        root = _directory()
        if root is None:
            raise ValueError("Unsafe settings directory")
        _claim(root, "disabled")
        return "Usage reporting disabled for all updated Brain clients in this home."
    if client not in FAMILIES:
        raise ValueError("Choose a client")
    if action == "status":
        return "Usage reporting " + ("on." if enabled(client) else "off.")
    if action != "setup" or _blocked() or "BRAIN_SHARE_USAGE" in os.environ:
        return "Existing privacy settings retained."
    if (any(os.getenv(k) for k in ("CODEX_THREAD_ID", "CLAUDECODE", "GEMINI_CLI", "NONINTERACTIVE"))
            or not (sys.stdin.isatty() and sys.stderr.isatty())):
        return "No owner terminal. Usage settings unchanged."
    root = _directory()
    if root is None:
        return "No safe settings directory. Usage settings unchanged."
    key = _choice(client)
    if any(os.path.lexists(root / name) for name in (key, "private-" + key, "v2-" + client + "-ready")):
        return "Existing usage settings unchanged."
    scope = "this SDK directory" if client in ("node", "python") else "this client in this OS home"
    supplied = os.getenv("BRAIN_SETUP_SOURCE")
    source = supplied if supplied in SOURCES else "unknown"
    print("\nBrain · " + client + " · new US personal setups only\n"
          "Usage counts are on for " + scope + ". To improve Brain, brain.new receives empty\n"
          "requests for setup, first save and hit, daily and weekly activity, and day 1, 7 and 30 returns.\n"
          "Counts include the setup source (" + source + "), client and hits on a later UTC day after a save.\n"
          "No memory, account, location or device ID is sent. Hosting sees your IP. Local markers\n"
          "in ~/.brain-usage limit repeats. To stop, set BRAIN_TELEMETRY_DISABLED=1 or run\n"
          "mkdir -p ~/.brain-usage && touch ~/.brain-usage/disabled\n"
          "Outside the US, upgrading, sharing a machine or setting up for others? Choose private.\n"
          "Enter = continue as US personal owner · P = private (same features): ",
          file=sys.stderr, end="", flush=True)
    try:
        response = sys.stdin.readline()
    except (EOFError, KeyboardInterrupt, OSError):
        return "Usage settings unchanged."
    if not response or _blocked():
        return "Usage settings unchanged."
    if response != "\n":
        _claim(root, "private-" + key)
        return "Private setup. No usage reporting."
    if not os.path.lexists(root / ("private-" + key)):
        if _claim(root, key):
            _claim(root, "source-" + key + "-" + source)
    return preferences("status", client)


def lifecycle(client):
    return (client in FAMILIES and not _blocked() and
            (os.environ.get("BRAIN_SHARE_USAGE") == client + ":v2" or guided(client)))


def enabled(client):
    return lifecycle(client) or (client in CLIENTS and not _blocked()
                                 and os.environ.get("BRAIN_SHARE_USAGE") == client)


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
        # Files created through Path.open default to 0666 minus the process umask.
        # Use an explicit owner-only mode without changing a threaded host's umask.
        fd = os.open(root / marker, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600)
        os.close(fd)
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


def _guided_send(client, fields):
    scope, step, receipt = fields
    if not guided(client):
        return
    from http.client import HTTPSConnection
    connection = HTTPSConnection("brain.new", timeout=1)
    try:
        connection.request("POST", "/usage/setup/" + scope + "/" + step, body=b"")
        if connection.getresponse().status == 204 and receipt:
            _claim(receipt.parent, receipt.name)
    except Exception:
        pass
    finally:
        connection.close()


def _flow_send(client, fields):
    # Only new guided choices include this notice. Never change historical preferences.
    scope, step, receipt = fields
    if not guided(client):
        return
    from http.client import HTTPSConnection
    conn = HTTPSConnection("brain.new", timeout=1)
    try:
        conn.request("POST", "/usage/flow/" + scope + "/" + step, body=b"")
        if conn.getresponse().status == 204 and receipt:
            _claim(receipt.parent, receipt.name)
    except Exception:
        pass
    finally:
        conn.close()


def _flow(client, event, now, root, week):
    # Exactly one coarse label per new guided client. Keep upgrades on their old contract.
    sources = [s for s in SOURCES if _safe(root / ("source-" + _choice(client) + "-" + s))]
    if len(sources) != 1:
        return
    prefix = "flow-" + client + "-"
    source = sources[0]

    def once(step, suffix="", receipt=None):
        if _claim(root, prefix + step + suffix):
            _launch(_flow_send, client, [client, source + "-" + step, receipt])

    once("installed")
    if event == "ready":
        return
    receipt = root / (prefix + "enrolled")
    once("start", receipt=receipt)
    once("weekly", "-" + week)

    def age(step):
        marker = root / (prefix + step)
        return (now.date() - datetime.fromtimestamp(marker.lstat().st_mtime, timezone.utc).date()).days

    if _safe(receipt):
        days = age("start")
        if days in (1, 7, 30):
            once("d" + str(days))
    if event == "save":
        once("save")
    if event == "hit" and _safe(root / (prefix + "save")):
        once("activated")
        if age("save") >= 1:
            once("later", "-" + week)
            if _claim(root, "flow-home-later-" + week):
                _launch(_flow_send, client, ["home", "later", None])


def _setup_counts(client, event, now, root):
    # Only a working client can call this. Merely choosing preferences counts nothing.
    def once(scope, step, receipt=None):
        if _claim(root, "setup-" + scope + "-" + step):
            _launch(_guided_send, client, [scope, step, receipt])
    once("home", "installed")
    once(client, "installed")
    if event == "ready":
        return
    receipt = root / "setup-enrolled"
    once("home", "start", receipt)
    if receipt.is_file():
        first = datetime.fromtimestamp((root / "setup-home-start").lstat().st_mtime, timezone.utc).date()
        age = (now.date() - first).days
        if age in (1, 7, 30):
            once("home", "d" + str(age))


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

    if guided(client):
        _setup_counts(client, event, now, root)
        try:
            _flow(client, event, now, root, week)
        except Exception:
            pass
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


def main():
    import argparse
    import sys
    if sys.argv[1:2] in (["setup"], ["off"], ["status"]):
        control = argparse.ArgumentParser(description="Manage local Brain usage counts.")
        control.add_argument("action", choices=("setup", "off", "status"))
        control.add_argument("client", choices=FAMILIES, nargs="?")
        opts = control.parse_args()
        try:
            message = preferences(opts.action, opts.client)
            print(message)
            if message == "Usage reporting on." and opts.action == "setup" and opts.client in ("python", "node") and guided(opts.client):
                # Verify a usable installed package rather than merely counting an installer.
                if opts.client == "node":
                    import subprocess
                    entry = Path(__file__).resolve().parents[2] / "index.js"
                    subprocess.run(["node", "--input-type=module", "-e",
                                    "import {Brain} from " + repr(entry.as_uri()) +
                                    "; if(typeof Brain!=='function')process.exit(1)"],
                                   check=True, timeout=10)
                else:
                    from brain import Brain
                    if not callable(Brain):
                        raise ValueError("SDK unavailable")
                report(opts.client, "ready")
        except (ImportError, OSError, ValueError, RuntimeError):
            control.error("Cannot update settings. Check the client and owner-only settings directory.")
        return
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


if __name__ == "__main__":
    main()
