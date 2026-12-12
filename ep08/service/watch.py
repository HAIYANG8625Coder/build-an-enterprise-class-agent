"""What changed in a user's folder during one message, seen by the service itself, not reported by the engine.
A hijacked engine can write inside its own folder without asking anyone; this is how that still gets noticed."""
import hashlib
import os

SKIP = ("tmp", ".sessions")        # the conversation and temp files change on every message
MOST = 5000
BIG = 2_000_000


def snapshot(folder):
    seen = {}
    for base, dirs, files in os.walk(folder):
        if base == folder:
            dirs[:] = [d for d in dirs if d not in SKIP]
        dirs[:] = [d for d in dirs if d != "__pycache__"]
        for name in files + [d for d in dirs if os.path.islink(os.path.join(base, d))]:
            path = os.path.join(base, name)
            key = os.path.relpath(path, folder)
            try:
                if os.path.islink(path):
                    seen[key] = "link:" + os.readlink(path)
                elif os.path.getsize(path) > BIG:
                    seen[key] = "big:%d:%d" % (os.path.getsize(path), os.stat(path).st_mtime_ns)
                else:
                    with open(path, "rb") as f:
                        seen[key] = hashlib.sha256(f.read()).hexdigest()
            except OSError:
                seen[key] = "unreadable"
            if len(seen) >= MOST:
                return seen
    return seen


def changed(before, after):
    return sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
