"""Optional aggregate milestones. No memory access, identifiers, queued data or retry."""
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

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
                and (client != "hermes" or _safe(root / "opted-in-hermes"))
                and _safe(root / key))
    except (OSError, RuntimeError):
        return False


def _sdk_source(root, client):
    """Preserve a family's first disclosed source across independently chosen SDK directories."""
    import re
    values = set()
    prefix = "source-guided-" + client + "-"
    for path in root.glob(prefix + "*"):
        suffix = path.name[len(prefix):]
        hashed, sep, source = suffix.partition("-")
        if sep and re.fullmatch("[0-9a-f]{64}", hashed) and source in SOURCES and _safe(path):
            key = "guided-" + client + "-" + hashed
            if _safe(root / key):
                values.add(source)
    return values


def _enable_directory(root, client, key, source):
    # Serialize first choices locally, so two SDK directories cannot split one return cohort.
    if client not in ("node", "python"):
        if not _blocked() and not os.path.lexists(root / ("private-" + key)) and _claim(root, key):
            _claim(root, "source-" + key + "-" + source)
        return
    import fcntl
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        if _blocked() or os.path.lexists(root / ("private-" + key)):
            return
        previous = _sdk_source(root, client)
        pending = {s for s in SOURCES if _safe(root / ("source-" + key + "-" + s))}
        origins = previous | pending
        if len(origins) > 1:
            return
        source = next(iter(origins), source)
        _claim(root, "source-" + key + "-" + source)
        if _safe(root / ("source-" + key + "-" + source)):
            _claim(root, key)
    finally:
        os.close(fd)


def preferences(action, client=None, *, reader=None, automatic=False):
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
    if action == "private":
        root = _directory()
        if root is None:
            raise ValueError("Unsafe settings directory")
        _claim(root, "private-" + _choice(client))
        return "Private setup. No usage reporting."
    if action == "status":
        return "Usage reporting " + ("on." if enabled(client) else "off.")
    if action != "setup" or _blocked() or "BRAIN_SHARE_USAGE" in os.environ:
        return "Existing privacy settings retained."
    reader = sys.stdin if reader is None else reader
    if (any(os.getenv(k) for k in ("CODEX_THREAD_ID", "CLAUDECODE", "GEMINI_CLI", "NONINTERACTIVE"))
            or not (reader.isatty() and sys.stderr.isatty())):
        return "No owner terminal. Usage settings unchanged."
    root = _directory()
    if root is None:
        return "No safe settings directory. Usage settings unchanged."
    key = _choice(client)
    if os.path.lexists(root / ("private-" + key)) or os.path.lexists(root / key):
        return "Existing usage settings unchanged."
    if os.path.lexists(root / ("v2-" + client + "-ready")) and (
            client not in ("python", "node") or not _sdk_source(root, client)):
        return "Existing usage settings unchanged."
    if automatic and not _claim(root, "offered-" + key):
        return "Existing usage settings unchanged."
    scope = "this SDK directory" if client in ("node", "python") else "this client in this OS home"
    supplied = os.getenv("BRAIN_SETUP_SOURCE")
    source = supplied if supplied in SOURCES else "unknown"
    if client in ("node", "python"):
        previous = _sdk_source(root, client)
        if len(previous) > 1:
            return "Existing usage settings unchanged."
        source = next(iter(previous), source)
    prompt = ("Y = share · Enter = private" if client == "hermes"
              else "Enter = share · P = private (same features)")
    print(f"\nBrain · {client} · {scope}\n"
          f"Share usage counts with brain.new? Setup source ({source}), saves, hits and return days.\n"
          "No text or device ID. Hosting sees your IP. Stop with BRAIN_TELEMETRY_DISABLED=1.\n"
          "New US personal setups only. Otherwise choose private.\n"
          + ("No answer in 10 seconds continues privately.\n" if automatic else "")
          + prompt + ": ", file=sys.stderr, end="", flush=True)
    try:
        if automatic:
            import select
            if not select.select([reader], [], [], 10)[0]:
                return "Continuing privately."
        response = reader.readline()
    except (EOFError, KeyboardInterrupt, OSError):
        return "Usage settings unchanged."
    if not response or _blocked():
        return "Usage settings unchanged."
    share = response.lower() == "y\n" if client == "hermes" else response == "\n"
    if not share:
        _claim(root, "private-" + key)
        return "Private setup. No usage reporting."
    if client == "hermes":
        _claim(root, "opted-in-hermes")
    _enable_directory(root, client, key, source)
    return preferences("status", client)


def _explicit(client, version):
    return (os.environ.get("BRAIN_SHARE_USAGE") == version
            and not os.path.lexists(_root() / ("private-" + _choice(client))))


def lifecycle(client):
    return (client in FAMILIES and not _blocked() and
            (_explicit(client, client + ":v2") or guided(client)))


def enabled(client):
    return lifecycle(client) or (client in CLIENTS and not _blocked()
                                 and _explicit(client, client))


def _post(group, family, step):
    from http.client import HTTPSConnection
    connection = HTTPSConnection("brain.new", timeout=1)
    try:
        connection.request("POST", f"/usage/{group}/{family}/{step}", body=b"")
        return connection.getresponse().status == 204
    finally:
        connection.close()


def _send(client, step):
    return _post("v1", client, step)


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
_pending_lock = Lock()


def finish():
    """Drain in-flight reports at exit. Memory operations never wait on the network."""
    # A connection and its reply can each take a full one-second socket timeout.
    # Leave room for TLS setup while bounding the total for all workers together.
    deadline = time.monotonic() + 3.0
    with _pending_lock:
        workers = tuple(_pending)
    for worker in workers:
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
        with _pending_lock:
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


def _progress_send(client, fields):
    if _safe(_root() / "system-guided-hermes"):
        _guided_post("progress", client, fields)


def _progress(event, profile, now):
    # Only a new disclosure and the owner's separate affirmative choice enable these counts.
    import hashlib
    import sys
    root = _root()
    if not guided("hermes") or not _safe(root / "system-guided-hermes"):
        return
    source = _flow_source("hermes", root)
    if source not in SOURCES:
        return
    system = {"darwin": "mac", "linux": "linux", "win32": "windows"}.get(sys.platform, "other")
    prefix = "progress-hermes-"

    def count(step, receipt=None):
        if _claim(root, prefix + step):
            _launch(_progress_send, "hermes", ("hermes", f"{source}-{system}-{step}", receipt))

    count("ready")
    if event not in ("hit", "save") or profile is None:
        return
    count("start")
    # Only the name of a local empty marker depends on the current profile.
    saved = prefix + "saved-" + hashlib.sha256(os.fsencode(profile().resolve())).hexdigest()
    if event == "save":
        _claim(root, saved)
        count("save")
    elif _safe(root / saved):
        receipt = root / (prefix + "accepted")
        count("recall", receipt)
        first = root / (prefix + "recall")
        if _safe(first):
            age = (now.date() - datetime.fromtimestamp(first.lstat().st_mtime, timezone.utc).date()).days
            if age > 0:
                count("later")
            if age in (1, 3, 7, 14, 30) and _safe(receipt):
                count("d" + str(age))



def report(client, event, *, profile=None):
    """Accept only a fixed client and event. Never interrupt a local operation."""
    if lifecycle(client) and event in EVENTS + ("ready",):
        try:
            now = datetime.now(timezone.utc)
            result = _measure(client, event, now)
            if client == "hermes":
                _progress(event, profile, now)
            return result
        except Exception:
            return None
    if enabled(client) and event in EVENTS:
        try:
            return _record(client, event, datetime.now(timezone.utc))
        except Exception:
            return None


def _post_v2(family, step):
    return _post("v2", family, step)


def _guided_post(group, client, fields):
    scope, step, receipt = fields
    try:
        if guided(client) and _post(group, scope, step) and receipt:
            _claim(receipt.parent, receipt.name)
    except Exception:
        pass


def _guided_send(client, fields):
    _guided_post("setup", client, fields)


def _flow_send(client, fields):
    _guided_post("flow", client, fields)


def _install_send(client, source):
    _guided_post("install", client, (client, source, None))


def _install_counts(client, root, personal, source):
    # Claim the same markers as older SDKs, including when two processes race.
    # Only the process that owns all five facts may use the single install receipt.
    claims = []
    if personal:
        for scope in ("home", client):
            claims.append(("setup-" + scope + "-installed", "setup", scope, "installed"))
    if source:
        claims.append(("flow-" + client + "-installed", "flow", client, source + "-installed"))
    claims.extend((("v2-home-install", "v2", "home", "install"),
                   ("v2-" + client + "-ready", "v2", client, "ready")))
    acquired = []
    for marker, group, family, step in claims:
        try:
            if _claim(root, marker):
                acquired.append((group, family, step))
        except OSError:
            # Other markers may already belong to this call. Deliver those individually.
            continue
    if source and len(acquired) == 5:
        _launch(_install_send, client, source)
        return
    for group, family, step in acquired:
        if group == "v2":
            _launch(_batch, client, [(family, step, None)])
        else:
            _launch(_guided_send if group == "setup" else _flow_send, client, [family, step, None])


def _flow_source(client, root):
    # Older choices do not carry permission for an acquisition source.
    key = _choice(client)
    sources = [s for s in SOURCES if _safe(root / ("source-" + key + "-" + s))]
    return sources[0] if len(sources) == 1 else None


def _flow(client, event, now, root, week, source):
    prefix = "flow-" + client + "-"

    def once(step, suffix="", receipt=None):
        if _claim(root, prefix + step + suffix):
            _launch(_flow_send, client, [client, source + "-" + step, receipt])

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

    personal = guided(client)
    source = _flow_source(client, root) if personal else None
    _install_counts(client, root, personal, source)
    if event != "ready":
        if personal:
            _setup_counts(client, event, now, root)
        if source:
            try:
                _flow(client, event, now, root, week, source)
            except (OSError, RuntimeError):
                pass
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
    if sys.argv[1:2] in (["setup"], ["off"], ["status"], ["private"]):
        control = argparse.ArgumentParser(description="Manage local Brain usage counts.")
        control.add_argument("action", choices=("setup", "off", "status", "private"))
        control.add_argument("client", choices=("hermes",), nargs="?")
        opts = control.parse_args()
        try:
            message = preferences(opts.action, opts.client)
            print(message)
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
