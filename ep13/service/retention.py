"""Episode 13: what is kept, for how long, and the sweep that removes the rest.

    sweep(...)         delete old sessions, clear old request text, delete old audit days (after a checkpoint), redact idle
                       conversations, delete old spend rows. dry_run=True only counts.
    erase_person(...)  remove one person: folder, conversations, rows. Their audit lines stay (see the note below).
    inventory(...)     list every place the service keeps data.

The audit log is a hash chain. Deleting its old days without a word looks like tampering (verify says "a line is missing"),
so the sweep first writes anchors/<tenant>.base: the number and hash of the last line it is about to delete. verify() starts
from there. Deleting a day with no base is still caught.

Audit lines hold ids and actions, never content, so erasing a person does not touch them: they leave when the audit limit
ends. That is a choice, and it is said out loud, not hidden."""
import glob
import json
import os
import re
import shutil
import time

import audit
import auth
import redact

DAY = 86400
DEFAULTS = {"sessions": 30, "request_text": 7, "audit": 365, "spend": 400, "idle_redact_minutes": 60}


def limits():
    """The limits, from the environment (RETENTION_*_DAYS) or the defaults. Zero or less is refused: no sweep that deletes today."""
    out = dict(DEFAULTS)
    for key, name in (("sessions", "RETENTION_SESSIONS_DAYS"), ("request_text", "RETENTION_REQUEST_DAYS"),
                      ("audit", "RETENTION_AUDIT_DAYS"), ("spend", "RETENTION_SPEND_DAYS"),
                      ("idle_redact_minutes", "RETENTION_REDACT_IDLE_MINUTES")):
        if os.environ.get(name):
            out[key] = max(1, int(os.environ[name]))
    return out


def _day(t):
    return time.strftime("%Y-%m-%d", time.gmtime(t))


def _session_file(home, tenant, user_id, session_id):
    return os.path.join(home, "tenants", tenant, user_id.split("@")[0], ".sessions", session_id + ".json")


def _write_base(path, n, digest):
    with open(path + ".new", "w", encoding="ascii") as f:
        json.dump({"n": n, "hash": digest}, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".new", path)


def sweep_audit(book, tenant, cutoff_day, dry_run=False):
    """Deletes day files older than cutoff_day, never the newest one. Writes the base first. Returns the days deleted."""
    folder, _ = book.paths(tenant)
    days = sorted(glob.glob(os.path.join(folder, "*.jsonl")))
    old = [p for p in days[:-1] if os.path.basename(p)[:-6] < cutoff_day]
    if not old or dry_run:
        return [os.path.basename(p)[:-6] for p in old]
    with book.lock:
        last = None
        with open(old[-1], "rb") as f:
            for raw in f:
                last = json.loads(raw.decode("ascii"))
        if last is None:
            return []
        _write_base(book.base(tenant), last["n"], last["hash"])
        for path in old:
            os.remove(path)
    return [os.path.basename(p)[:-6] for p in old]


def sweep(home, store, book, now, days=None, dry_run=False, tenant=None):
    """One pass. `tenant` limits it to one company (an admin's own); None is every company (the daily run)."""
    days = days or limits()
    report = {"dry_run": dry_run, "sessions_deleted": 0, "request_texts_cleared": 0, "audit_days_deleted": [],
              "files_redacted": 0, "secrets_redacted": 0, "spend_rows_deleted": 0}
    for row in store.old_sessions(now - days["sessions"] * DAY):
        if tenant is not None and row["tenant"] != tenant:
            continue
        report["sessions_deleted"] += 1
        if not dry_run:
            path = _session_file(home, row["tenant"], row["user_id"], row["id"])
            if os.path.isfile(path):
                os.remove(path)
            store.delete_session(row["id"])
    if tenant is None:
        if not dry_run:
            report["request_texts_cleared"] = store.clear_old_calls(now - days["request_text"] * DAY)
            report["spend_rows_deleted"] = store.delete_old_spend(_day(now - days["spend"] * DAY))
        for name in sorted(os.listdir(book.logs)) if os.path.isdir(book.logs) else []:
            if name != audit.SERVICE:
                report["audit_days_deleted"] += [name + "/" + d for d in
                                                 sweep_audit(book, name, _day(now - days["audit"] * DAY), dry_run)]
    else:
        report["audit_days_deleted"] = [tenant + "/" + d for d in
                                        sweep_audit(book, tenant, _day(now - days["audit"] * DAY), dry_run)]
    quiet = now - days["idle_redact_minutes"] * 60       # a conversation in use is left alone; an idle one is redacted
    for path in glob.glob(os.path.join(home, "tenants", tenant or "*", "*", ".sessions", "*.json")):
        try:
            if os.path.getmtime(path) > quiet:
                continue
        except OSError:
            continue
        if dry_run:
            continue
        n = redact.redact_file(path)
        report["files_redacted"] += 1 if n else 0
        report["secrets_redacted"] += n
    if not dry_run:
        for t in ([tenant] if tenant else [d for d in os.listdir(book.logs) if d != audit.SERVICE and os.path.isdir(os.path.join(book.logs, d))]):
            try:
                book.append(t, source="service", type="retention_sweep",
                            detail="sessions %d, texts %d, audit days %d, secrets %d" % (
                                report["sessions_deleted"], report["request_texts_cleared"],
                                len([d for d in report["audit_days_deleted"] if d.startswith(t + "/")]),
                                report["secrets_redacted"]))
            except audit.AuditError:
                pass
    return report


def erase_person(home, store, book, tenant, user_id, by):
    """Removes one person's folder (projects, conversations, temp files) and every row about them. Their audit lines stay.
    Returns what was removed. The audit line for the erasure itself is written first, so a failure to record stops it."""
    if store.user(user_id) is None or user_id.partition("@")[2] != tenant:
        return None
    book.append(tenant, source="service", type="erase_person", user=by, target=user_id, detail="folder and rows removed")
    folder = os.path.join(home, "tenants", tenant, user_id.split("@")[0])
    removed = {"folder": os.path.isdir(folder)}
    if removed["folder"]:
        shutil.rmtree(folder)
    removed.update(store.erase_user(user_id))
    return removed


def inventory(home, store):
    """Every place the service keeps data: where, who writes it, who can read it, whether it can hold content, how much, how old."""
    def stat(paths):
        files = [p for p in paths if os.path.isfile(p)]
        times = [os.path.getmtime(p) for p in files]
        return {"files": len(files), "bytes": sum(os.path.getsize(p) for p in files),
                "oldest": time.strftime("%Y-%m-%d", time.gmtime(min(times))) if times else None}
    counts = store.counts()
    rows = [
        ("database", "data/agentd.db", "service", "service only", "approvals.call: the real call text", stat(glob.glob(os.path.join(home, "data", "agentd.db*"))),
         "users %d, sessions %d, approvals %d, spend rows %d" % (counts["users"], counts["sessions"], counts["approvals"], counts["spend"])),
        ("audit log", "audit/<tenant>/<day>.jsonl", "service", "service only", "no: ids, actions, fingerprints", stat(glob.glob(os.path.join(home, "audit", "*", "*.jsonl"))), ""),
        ("anchors", "anchors/<tenant>[.base]", "service", "service only", "no: a number and a hash", stat(glob.glob(os.path.join(home, "anchors", "*"))), ""),
        ("conversations", "tenants/<t>/<u>/.sessions/<id>.json", "the person's engine", "that person (and the service)", "YES: every tool result, in plain text", stat(glob.glob(os.path.join(home, "tenants", "*", "*", ".sessions", "*.json"))), ""),
        ("projects", "tenants/<t>/<u>/<project>/", "that person", "that person (and the service)", "YES: the work itself", stat([p for p in glob.glob(os.path.join(home, "tenants", "*", "*", "*", "**"), recursive=True) if "/.sessions/" not in p and "/tmp/" not in p]), ""),
        ("temp files", "tenants/<t>/<u>/tmp/", "that person's commands", "that person (and the service)", "YES: whatever a command left", stat(glob.glob(os.path.join(home, "tenants", "*", "*", "tmp", "**"), recursive=True)), ""),
    ]
    return [dict(zip(("store", "where", "written_by", "readable_by", "content", "size", "note"), r)) for r in rows]


def main(argv):
    """python3 service/retention.py inventory|sweep [--dry-run]   (the sweep through the running service is POST /retention/sweep)"""
    import store as store_module
    home = os.environ["AGENTD_HOME"]
    store = store_module.Store(os.path.join(home, "data", "agentd.db"))
    if argv[:1] == ["inventory"]:
        for r in inventory(home, store):
            print("%-14s %-38s content: %-40s %s files, %s bytes, oldest %s %s" % (
                r["store"], r["where"], r["content"], r["size"]["files"], r["size"]["bytes"], r["size"]["oldest"], r["note"]))
        return 0
    if argv[:1] == ["sweep"] and "--dry-run" in argv:
        print(json.dumps(sweep(home, store, audit.Book(home), time.time(), dry_run=True), indent=1))
        return 0
    print(main.__doc__)
    return 2


if __name__ == "__main__":
    import sys
    sys.exit(main(sys.argv[1:]))
