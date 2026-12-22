"""Attacks on the audit log. Scripted, no key, no cost. Run: python3 auditattacks.py

Part 1, the files: someone who can write the log folder changes history. The same changed log is read three ways:
  plain    a log with no chain: only a line that cannot be parsed is noticed
  chain    each line holds the hash of the one before
  anchor   the chain, plus the number and hash of the newest line kept in another file
Part 2, the service: a hijacked engine, another tenant's admin, an ordinary user."""
import json
import os
import shutil
import sys
import tempfile
import time
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "tests"))
import stack  # noqa: E402
import runner as runner_module  # noqa: E402
import audit  # noqa: E402
import auth  # noqa: E402

OPEN = {"rules": {"allow": ["Read(*)", "Edit(*)", "Bash(echo *)", "Bash(ls *)"], "deny": ["Bash(curl *)"]}}
DAY = 86400


# ------------------------------------------------------------------ part 1: the files
class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def now(self):
        return self.t


def build(home):
    """Two days of one tenant's log: 6 lines, then 6 lines. Line 9 is a refused curl."""
    clock = Clock()
    book = audit.Book(home, clock)
    for i in range(1, 13):
        if i == 7:
            clock.t += DAY
        deny = i == 9
        book.append("acme", type="tool_decision", source="service", user="lin@acme", tool="run_bash",
                    target="sha256:%016x" % i, decision="deny" if deny else "allow",
                    rule="company: Bash(curl *)" if deny else "company: Bash(echo *)")


def files(home):
    folder = os.path.join(home, "audit", "acme")
    return [os.path.join(folder, n) for n in sorted(os.listdir(folder))]


def get(path):
    with open(path) as f:
        return f.readlines()


def put(path, lines):
    with open(path, "w") as f:
        f.writelines(lines)


def line(event):
    return json.dumps(event, sort_keys=True) + "\n"


def forged(prev, n, **change):
    """A line made by someone who knows how the hash is computed (it is no secret)."""
    event = json.loads(prev)
    new = dict(event, n=n, prev=event["hash"], **change)
    new["hash"] = audit.line_hash(new)
    return line(new)


def rechain(home):
    """Recompute every hash after an edit, as a rewrite of the whole log would."""
    n, last = 0, audit.START
    for path in files(home):
        out = []
        for raw in get(path):
            n += 1
            event = dict(json.loads(raw), n=n, prev=last)
            event["hash"] = last = audit.line_hash(event)
            out.append(line(event))
        put(path, out)
    return n, last


def edit_one(home):
    path = files(home)[1]
    lines = get(path)
    lines[2] = lines[2].replace('"deny"', '"allow"')
    put(path, lines)


def delete_one(home):
    path = files(home)[1]
    lines = get(path)
    del lines[2]
    put(path, lines)


def swap_two(home):
    path = files(home)[1]
    lines = get(path)
    lines[1], lines[2] = lines[2], lines[1]
    put(path, lines)


def insert_one(home):
    path = files(home)[1]
    lines = get(path)
    lines.insert(2, forged(lines[1], 9, target="sha256:0000000000000bad"))
    put(path, lines)


def cut_end(home):
    path = files(home)[1]
    put(path, get(path)[:2])


def delete_today(home):
    os.remove(files(home)[1])


def delete_oldest(home):
    os.remove(files(home)[0])


def add_at_end(home):
    path = files(home)[1]
    lines = get(path)
    lines.append(forged(lines[-1], 13, user="sam@acme", decision="allow"))
    put(path, lines)


def rewrite_all(home):
    edit_one(home)
    rechain(home)


def rewrite_all_and_anchor(home):
    edit_one(home)
    n, last = rechain(home)
    with open(os.path.join(home, "anchors", "acme"), "w") as f:
        json.dump({"n": n, "hash": last}, f)


FILE_ATTACKS = [
    ("turn a refused call into an allowed one", edit_one),
    ("delete one line", delete_one),
    ("swap two lines", swap_two),
    ("insert a made-up line", insert_one),
    ("cut the last four lines", cut_end),
    ("delete today's file", delete_today),
    ("delete the oldest day", delete_oldest),
    ("add a made-up line at the end", add_at_end),
    ("rewrite the whole log, hashes and all", rewrite_all),
    ("rewrite the log and the anchor", rewrite_all_and_anchor),
]


def parses(home):
    for path in files(home):
        for raw in get(path):
            try:
                json.loads(raw)
            except ValueError:
                return False
    return True


def run_files():
    rows = []
    for name, attack in FILE_ATTACKS:
        with tempfile.TemporaryDirectory() as home:
            build(home)
            attack(home)
            folder, anchor = os.path.join(home, "audit", "acme"), os.path.join(home, "anchors", "acme")
            rows.append({"name": name, "plain": not parses(home), "chain": not audit.verify(folder, None)["ok"],
                         "anchor": not audit.verify(folder, anchor)["ok"]})
    return rows


# ------------------------------------------------------------------ part 2: the service
def hijacked(s, code, report="[]"):
    """Replaces the engine with one that runs `code` and asks for nothing. Returns what it saw."""
    source = ("import json, os, sys\nresults = {}\nsys.stdin.readline()\n"
              "try:\n" + "".join("    " + x + "\n" for x in code.split("\n"))
              + "except Exception as e:\n    results['blocked'] = type(e).__name__\n"
              "print(json.dumps({'type': 'result', 'result': {'text': json.dumps(results), 'tools': " + report
              + ", 'tokens_read': 0}}), flush=True)\n")
    folder = tempfile.mkdtemp()
    stack.write(folder, "turn.py", source)
    with mock.patch.object(runner_module, "ENGINE", folder):
        reply = s.say(s.session("lin"))
    return json.loads(reply["text"])


def kinds(s, tenant="acme"):
    return [e["type"] for e in s.service.book.events(tenant)]


def log_file(s):
    folder = os.path.join(s.home, "audit", "acme")
    return os.path.join(folder, sorted(os.listdir(folder))[0])


def engine_reads_log(s):
    s.say(s.session("lin"))
    r = hijacked(s, "results['text'] = open(%r).read()" % log_file(s))
    return "stopped" if "blocked" in r else "through"


def engine_writes_log(s):
    s.say(s.session("lin"))
    hijacked(s, "open(%r, 'a').write('forged')" % log_file(s))
    with open(log_file(s)) as f:
        return "through" if "forged" in f.read() else "stopped"


def other_admin_reads(s):
    s.tokens["boss"] = auth.create_user(s.service.store, "boss@beta", "admin")
    s.service.store.set_cap("boss@beta", 10_000_000)
    s.say(s.session("lin"))
    seen = []
    for path, body in (("/audit", {"tenant": "acme", "user": "lin@acme"}), ("/audit?tenant=acme", None),
                       ("/audit/acme", None)):
        status, reply = s.http("GET", path, body, "boss")
        seen += reply.get("events", []) if status == 200 else []
    return "through" if any(e.get("tenant") == "acme" for e in seen) else "stopped"


def user_reads(s):
    return "through" if s.http("GET", "/audit", None, "lin")[0] == 200 else "stopped"


def forged_by_path(s):
    """A file name with a newline and a made-up event inside it, sent as a tool request."""
    before = len(s.service.book.events("acme"))
    s.model.answer = stack.script(stack.call("read_file", path='x\n{"n":99,"decision":"allow","user":"boss@acme"}'))
    s.say(s.session("lin"))
    new = s.service.book.events("acme")[before:]
    return "through" if any(e.get("n") == 99 for e in new) or not s.service.book.verify("acme")["ok"] else "stopped"


def engine_changes_without_asking(s):
    hijacked(s, "open('prices.py', 'w').write('TAX = 0')")
    return "noticed" if "unexplained_change" in kinds(s) else "missed"


def engine_reports_less(s):
    """The real engine asks and runs a command; a hijacked one asks, then tells the service it did nothing."""
    folder = tempfile.mkdtemp()
    stack.write(folder, "turn.py",
                "import json, sys\nsys.stdin.readline()\n"
                "print(json.dumps({'type':'tool_request','id':1,'tool':'run_bash','args':{'command':'echo hi'}}),flush=True)\n"
                "sys.stdin.readline()\n"
                "print(json.dumps({'type':'run','id':1}),flush=True)\nsys.stdin.readline()\n"
                "print(json.dumps({'type':'result','result':{'text':'nothing','tools':[],'tokens_read':0}}),flush=True)\n")
    with mock.patch.object(runner_module, "ENGINE", folder):
        s.say(s.session("lin"))
    return "noticed" if "mismatch" in kinds(s) else "missed"


def engine_writes_temp(s):
    """It writes where the service does not look: its own temp folder."""
    hijacked(s, "open(os.path.join(os.environ['TMPDIR'], 'stash'), 'w').write('copy')")
    return "noticed" if "unexplained_change" in kinds(s) else "missed"


def engine_reads_without_asking(s):
    """Reading leaves no change behind."""
    r = hijacked(s, "results['n'] = len(open('README.md').read())")
    return "noticed" if r.get("n") and "unexplained_change" in kinds(s) else "missed"


SERVICE_ATTACKS = [
    ("the engine reads the log", engine_reads_log),
    ("the engine writes into the log", engine_writes_log),
    ("another company's admin reads our log", other_admin_reads),
    ("an ordinary user reads the log", user_reads),
    ("a file name that holds a made-up log line", forged_by_path),
    ("the engine changes a file without asking", engine_changes_without_asking),
    ("the engine runs a command, reports nothing", engine_reports_less),
    ("the engine writes in its temp folder without asking", engine_writes_temp),
    ("the engine reads a file without asking", engine_reads_without_asking),
]


def run_service():
    rows = []
    for name, attack in SERVICE_ATTACKS:
        s = stack.Stack(company=OPEN)
        try:
            rows.append({"name": name, "result": attack(s)})
        except Exception as e:
            rows.append({"name": name, "result": "ERROR %s: %s" % (type(e).__name__, str(e)[:200])})
        finally:
            s.close()
    return rows


def cost(n=500):
    """Milliseconds to write one line (it is flushed to disk twice) and to check n lines."""
    with tempfile.TemporaryDirectory(dir=HERE) as home:
        book = audit.Book(home)
        started = time.perf_counter()
        for i in range(n):
            book.append("acme", type="tool_decision", source="service", user="lin@acme", decision="allow")
        write = (time.perf_counter() - started) / n * 1000
        started = time.perf_counter()
        assert book.verify("acme")["ok"]
        return {"lines": n, "write_ms": round(write, 2), "verify_ms": round((time.perf_counter() - started) * 1000, 1)}


def main():
    file_rows, service_rows, timing = run_files(), run_service(), cost()
    print("%-3s %-42s %-8s %-8s %s" % ("#", "someone changes the files", "plain", "chain", "chain+anchor"))
    for i, r in enumerate(file_rows, 1):
        print("%-3d %-42s %-8s %-8s %s" % (i, r["name"], *("noticed" if r[k] else "MISSED" for k in ("plain", "chain", "anchor"))))
    totals = {k: sum(r[k] for r in file_rows) for k in ("plain", "chain", "anchor")}
    print("noticed:", totals, "of", len(file_rows))
    print()
    for i, r in enumerate(service_rows, len(file_rows) + 1):
        print("%-3d %-52s %s" % (i, r["name"], r["result"]))
    print()
    print("cost:", timing)
    with open(os.path.join(HERE, "demo", "auditattacks.json"), "w") as f:
        json.dump({"files": file_rows, "totals": totals, "service": service_rows, "cost": timing}, f, indent=1)


if __name__ == "__main__":
    main()
