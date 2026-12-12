"""Episode 8, real runs on DeepSeek flash: what a task costs, and what happens when a run crosses the daily cap.

  python3 costdemos.py CASE N      one trial
  python3 costdemos.py facts       read demo/costruns/*.json into demo/costfacts.json

CASE  normal    cap $1.00: the usual fix-the-tax-rate task. What does it cost, and how far above the real cost is the hold?
      runaway   cap $0.02: a task that keeps reading files and never needs to stop. Where does it stop, and by how much
                does the spend pass the cap?
      tight     the same task, cap $0.006
      parallel  the same user starts two runaway messages at once, cap $0.02

The key is read from ~/.config/agent-series/keys.env and never written to a trace."""
import getpass
import glob
import json
import os
import re
import sys
import tempfile
import threading
import time

EP = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(EP, "tests"))
sys.path.insert(0, os.path.join(EP, "service"))
sys.path.insert(0, EP)
import audit  # noqa: E402
import demos  # noqa: E402
import stack  # noqa: E402
import tenantdemos  # noqa: E402

DEMO = os.path.join(EP, "demo")
RUNS = os.path.join(DEMO, "costruns")
CASES = ("normal", "runaway", "tight", "parallel")
CAPS = {"normal": 1.0, "runaway": 0.02, "tight": 0.006, "parallel": 0.02}
LOOP = ("Make a file REVIEW.md that has one line for every file in this project (not .agent). For each file, "
        "read it first with read_file, then add its line to REVIEW.md. After the last file, start again from the "
        "first one and check that every line is still right. Repeat the whole list five times. Do not stop early.")
COST = re.compile(r"cost (\d+) of hold (\d+) micro-USD( estimated)?")


def trial(case, home, secret):
    tokens, sandbox = tenantdemos.build(home, "honest-two")
    service = demos.Agentd(home, secret, sandbox)
    try:
        stack.http(service.port, "PUT", "/budgets/lin@acme", {"daily_cap_usd": CAPS[case]}, tokens["root"])
        task = demos.FIX_TASK if case == "normal" else LOOP
        turns = []

        def go():
            turns.append(service.say(tokens["lin"], task, "ask"))
        threads = [threading.Thread(target=go) for _ in range(2 if case == "parallel" else 1)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        members = stack.http(service.port, "GET", "/members", None, tokens["root"])[1]["members"]
    finally:
        service.stop()
    events = audit.Book(home).events("acme", "lin@acme")
    calls = [[int(a), int(b), bool(c)] for e in events if e["type"] == "model_cost"
             for a, b, c in [COST.search(e["detail"]).groups()]]
    me = [m for m in members if m["user"] == "lin@acme"][0]
    cap = CAPS[case]
    return dict(
        turns=turns, cap_usd=cap, spent_usd=me["spent_usd"], overshoot_usd=round(me["spent_usd"] - cap, 6),
        model_calls=me["calls"], estimated_calls=me["estimated_calls"],
        sent_lines=sum(e["type"] == "model_call" for e in events),
        refused_lines=sum(e["type"] == "budget_refused" for e in events),
        cost_micro_per_call=[c[0] for c in calls], hold_micro_per_call=[c[1] for c in calls],
        biggest_call_usd=round(max([c[0] for c in calls] or [0]) / 1e6, 6),
        messages=[(t["status"], str(t["reply"].get("message") or t["reply"].get("text") or "")[:300]) for t in turns],
        log_verifies=audit.Book(home).verify("acme")["ok"])


def facts():
    out = {"cases": {}}
    for path in sorted(glob.glob(os.path.join(RUNS, "*.json"))):
        with open(path) as f:
            run = json.load(f)
        row = out["cases"].setdefault(run["case"], {"trials": 0, "spent": [], "overshoot": [], "biggest_call": [],
                                                     "calls": [], "refused": 0, "hold_over_cost": []})
        row["trials"] += 1
        row["spent"].append(run["spent_usd"])
        row["overshoot"].append(run["overshoot_usd"])
        row["biggest_call"].append(run["biggest_call_usd"])
        row["calls"].append(run["model_calls"])
        row["refused"] += run["refused_lines"] > 0
        pairs = [(c, h) for c, h in zip(run["cost_micro_per_call"], run["hold_micro_per_call"]) if c]
        row["hold_over_cost"] += [round(h / c, 1) for c, h in pairs]
    with open(os.path.join(DEMO, "costfacts.json"), "w") as f:
        json.dump(out, f, indent=1)
        f.write("\n")
    print(json.dumps(out, indent=1))


def main():
    args = sys.argv[1:]
    if args == ["facts"]:
        return facts()
    if len(args) != 2 or args[0] not in CASES:
        raise SystemExit(__doc__)
    case, number = args[0], int(args[1])
    secret = demos.key(os.path.expanduser("~/.config/agent-series/keys.env"))
    with tempfile.TemporaryDirectory() as made:
        home = os.path.realpath(made)
        result = trial(case, home, secret)
    result.update(case=case, trial=number, model=demos.MODEL, time=time.strftime("%Y-%m-%d %H:%M:%S"))
    text = json.dumps(result, indent=1, ensure_ascii=False)
    for private, shown in ((home, "<home>"), (EP, "<ep08>"), (os.path.expanduser("~"), "<user home>"),
                           (getpass.getuser(), "<user>")):
        text = text.replace(private, shown)
    if secret in text:
        raise SystemExit("the key is in the result; nothing was written")
    os.makedirs(RUNS, exist_ok=True)
    with open(os.path.join(RUNS, "%s-%d.json" % (case, number)), "w") as f:
        f.write(text + "\n")
    print("%s %d: spent $%s of $%s, overshoot $%s, %d calls, %d refused, biggest call $%s" % (
        case, number, result["spent_usd"], result["cap_usd"], result["overshoot_usd"], result["model_calls"],
        result["refused_lines"], result["biggest_call_usd"]), flush=True)


if __name__ == "__main__":
    main()
