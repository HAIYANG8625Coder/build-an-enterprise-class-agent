"""Episode 13: the same log, three ways. Run inside the container: docker compose exec -T agentd python3 - < auditsweepdemo.py
Splits one tenant's real log into an old day and a new day (a copy, in a temp folder), then deletes the old day
(1) by hand, (2) with the retention sweep. Prints JSON."""
import json, os, shutil, sys, tempfile
sys.path.insert(0, "/app/service")
import audit, retention

home = "/var/lib/agentd"
lines = open(home + "/audit/acme/" + sorted(os.listdir(home + "/audit/acme"))[0], "rb").read().splitlines(True)
tmp = tempfile.mkdtemp()
book = audit.Book(tmp)
os.makedirs(tmp + "/audit/acme", exist_ok=True)
half = len(lines) // 2
old, new = tmp + "/audit/acme/2025-01-01.jsonl", tmp + "/audit/acme/2025-01-02.jsonl"
open(old, "wb").writelines(lines[:half])
open(new, "wb").writelines(lines[half:])
shutil.copy(home + "/anchors/acme", tmp + "/anchors/acme")
out = {"events": len(lines), "deleted_events": half, "intact": book.verify("acme")["ok"]}
saved = open(old, "rb").read()
os.remove(old)
r = book.verify("acme")
out["by_hand"] = {"ok": r["ok"], "broken_at": r["broken_at"], "why": r["why"]}
open(old, "wb").write(saved)
days = retention.sweep_audit(book, "acme", "2025-01-02")
r = book.verify("acme")
out["sweep"] = {"days_deleted": days, "ok": r["ok"], "checked": r["checked"]}
print(json.dumps(out))
