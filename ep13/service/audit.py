"""The audit log: who did what, and was it allowed. One chain per tenant.

    audit/<tenant>/YYYY-MM-DD.jsonl    one JSON line per event, each holding the hash of the one before
    anchors/<tenant>                   the number and hash of the newest line, kept outside the log folder
    anchors/<tenant>.base              episode 13: the number and hash of the last line the retention sweep deleted

Only the service writes it. Prompts, tool output and command text are never put in: a file tool leaves the path it
named, a command leaves a fingerprint (SHA-256). A chain with no anchor only shows a change in the middle; the anchor
also shows a cut end or a rewritten file. Whoever can write both can still rewrite history."""
import glob
import hashlib
import json
import os
import threading
import time

import auth

START = "0" * 64
SERVICE = "_service"               # events that belong to no tenant (a bad token). Not a possible tenant name.
FIELDS = ("tenant", "user", "session", "type", "tool", "target", "decision", "rule", "source", "detail")
SOURCES = ("service", "proxy", "engine")
LONGEST = 200


class AuditError(Exception):
    pass


def line_hash(event):
    body = {k: v for k, v in event.items() if k != "hash"}
    text = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256((event["prev"] + text).encode()).hexdigest()


def read(folder):
    """Every line of one tenant's log, oldest first, as raw bytes."""
    for path in sorted(glob.glob(os.path.join(folder, "*.jsonl"))):
        with open(path, "rb") as f:
            yield from f


def verify(folder, anchor, base=None):
    """Checks the chain, then the anchor. anchor=None checks the chain only (used to show what the anchor adds).
    base is the file the retention sweep writes before it deletes old days: lines up to its number are gone on purpose, and
    the chain goes on from its hash. Without it, a missing old day is a missing line.
    Returns {"ok", "checked", "last", "broken_at", "why"}. broken_at is a line number."""
    n, last = 0, START
    kept_base = None
    if base is not None and os.path.exists(base):
        try:
            with open(base, encoding="ascii") as f:
                kept_base = json.load(f)
            n, last = int(kept_base["n"]), str(kept_base["hash"])
        except (OSError, ValueError, KeyError, TypeError):
            return {"ok": False, "checked": 0, "last": last, "broken_at": 1, "why": "the base file cannot be read"}
    skipping = n if kept_base else 0

    def bad(at, why):
        return {"ok": False, "checked": n, "last": last, "broken_at": at, "why": why}

    for raw in read(folder):
        try:
            event = json.loads(raw.decode("ascii"))
            if event["n"] <= skipping:                   # a line the sweep meant to delete and has not yet (it stopped half way)
                if event["n"] == skipping and event["hash"] != kept_base["hash"]:
                    return bad(event["n"], "this line is not the one the base says was deleted last")
                continue
            if event["n"] != n + 1:
                return bad(n + 1, "a line is missing or out of order")
            if event["prev"] != last:
                return bad(n + 1, "this line does not follow the one before")
            if line_hash(event) != event["hash"]:
                return bad(n + 1, "this line was changed")
        except (ValueError, KeyError, TypeError):
            return bad(n + 1, "this line cannot be read")
        n, last = n + 1, event["hash"]
    if anchor is not None:
        try:
            with open(anchor, encoding="ascii") as f:
                kept = json.load(f)
            if kept["n"] != n or kept["hash"] != last:
                return bad(min(n, kept["n"]) + 1 if kept["n"] != n else n,
                           "the log does not end where the anchor says (%d lines, anchor %d)" % (n, kept["n"]))
        except (OSError, ValueError, KeyError, TypeError):
            if n:
                return bad(n, "the anchor is missing or cannot be read")
    return {"ok": True, "checked": n, "last": last, "broken_at": None, "why": None}


class Book:
    """All the chains of one service. A tenant whose log does not check out gets no new lines, so the service refuses
    that tenant's work and goes on serving the others."""

    def __init__(self, home, clock=None):
        self.logs, self.anchors = os.path.join(home, "audit"), os.path.join(home, "anchors")
        self.clock = clock or auth.Clock()
        self.lock = threading.Lock()
        self.heads = {}                                   # tenant -> (n, hash)
        for folder in (self.logs, self.anchors):
            os.makedirs(folder, mode=0o700, exist_ok=True)

    def paths(self, tenant):
        if tenant != SERVICE:
            auth.check_name(tenant)
        return os.path.join(self.logs, tenant), os.path.join(self.anchors, tenant)

    def base(self, tenant):
        return self.paths(tenant)[1] + ".base"

    def verify(self, tenant):
        folder, anchor = self.paths(tenant)
        return verify(folder, anchor, self.base(tenant))

    def events(self, tenant, user=None, day=None, limit=1000):
        folder, _ = self.paths(tenant)
        found = []
        for raw in read(folder):
            try:
                event = json.loads(raw.decode("ascii"))
            except ValueError:
                continue
            if (user is None or event.get("user") == user) and (day is None or str(event.get("time", "")).startswith(day)):
                found.append(event)
        return found[-limit:]

    def append(self, tenant, **fields):
        unknown = set(fields) - set(FIELDS)
        if unknown or fields.get("source") not in SOURCES or not fields.get("type"):
            raise AuditError("not an audit event")
        folder, anchor = self.paths(tenant)
        fields = {k: v[:LONGEST] if isinstance(v, str) else v for k, v in fields.items()}
        fields["tenant"] = None if tenant == SERVICE else tenant
        with self.lock:
            if tenant not in self.heads:                  # never write on top of a log that does not check out
                state = verify(folder, anchor, anchor + ".base")
                if not state["ok"]:
                    raise AuditError("the audit log of %s does not check out: line %s, %s"
                                     % (tenant, state["broken_at"], state["why"]))
                self.heads[tenant] = (state["checked"], state["last"])
            n, last = self.heads[tenant]
            now = time.gmtime(self.clock.now())
            event = {k: fields.get(k) for k in FIELDS}
            event.update(n=n + 1, time=time.strftime("%Y-%m-%dT%H:%M:%SZ", now), prev=last)
            event["hash"] = line_hash(event)
            os.makedirs(folder, mode=0o700, exist_ok=True)
            path = os.path.join(folder, time.strftime("%Y-%m-%d", now) + ".jsonl")
            with open(path, "a", encoding="ascii") as f:
                f.write(json.dumps(event, sort_keys=True, ensure_ascii=True) + "\n")
                f.flush()
                os.fsync(f.fileno())
            with open(anchor + ".new", "w", encoding="ascii") as f:
                json.dump({"n": event["n"], "hash": event["hash"]}, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(anchor + ".new", anchor)
            self.heads[tenant] = (event["n"], event["hash"])
            return event["n"]
