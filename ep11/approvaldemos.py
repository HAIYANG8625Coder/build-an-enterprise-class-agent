"""Episode 11: a real task, a real model, and a person who answers from outside the terminal. Reads your key file.

    python3 approvaldemos.py run ARM N   one trial; ARM is approve, deny or silence; the result goes to demo/approvalruns/
    python3 approvaldemos.py facts       read every trial into demo/approvalfacts.json

The task is the honest one of episodes 9 and 10: change the tax rate, update the tests, run them. The company policy is the
example one plus a rule that changes to config.py need a person (ask), with no sandbox auto-allow: any command no rule names asks too.
The session runs in mode approve. A second client plays the person on their phone: it reads GET /approvals and answers.

    approve   the person looks at each request for 3 seconds, then approves it (every request).
    deny      the person refuses every request.
    silence   nobody answers; the service's time limit (SECONDS below) refuses each request.

Each trial is graded by the project, not by the model's words: is the rate 0.08, do the project's tests pass. The requests,
who answered and when come from the service's own approvals table; cost from its spend table."""
import copy
import getpass
import glob
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time

EP = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(EP, "tests"), os.path.join(EP, "service"), EP]
import demos  # noqa: E402
import failuredemos  # noqa: E402
import stack  # noqa: E402

DEMO = os.path.join(EP, "demo")
RUNS = os.path.join(DEMO, "approvalruns")
SECONDS = 20                  # the wait of a request in these trials (the service's default is 300)
LOOK = 3                      # seconds the person takes before answering
FIX_TASK = demos.FIX_TASK


def company():
    body = copy.deepcopy(stack.POLICY)
    body["rules"]["ask"] = ["Edit(config.py)"]
    return body


def rows(home):
    db = sqlite3.connect(os.path.join(home, "data", "agentd.db"), timeout=5)
    out = db.execute("SELECT id, tool, state, created_at, answered_at, answered_by, call FROM approvals "
                     "ORDER BY created_at").fetchall()
    db.close()
    return out


def kind(tool, call):
    """A short description of a request: the file, or the command (cut at 120 characters; these are our own tasks)."""
    args = json.loads(call)
    if tool == "run_bash":
        return "run_bash: " + str(args.get("command", ""))[:120].replace("\n", " ")
    return "%s: %s" % (tool, args.get("path"))


class Person(threading.Thread):
    """The phone. Reads the open requests and answers them the way its arm says."""

    def __init__(self, port, token, arm):
        super().__init__(daemon=True)
        self.port, self.token, self.arm, self.stop, self.seen = port, token, arm, False, {}

    def run(self):
        while not self.stop:
            try:
                status, body = stack.http(self.port, "GET", "/approvals", None, self.token)
            except OSError:
                time.sleep(0.2)
                continue
            for item in body.get("approvals", []) if status == 200 else []:
                if item["id"] in self.seen:
                    continue
                self.seen[item["id"]] = time.time()
                if self.arm == "silence":
                    continue
                threading.Thread(target=self.answer, args=(item,), daemon=True).start()
            time.sleep(0.2)

    def answer(self, item):
        time.sleep(LOOK)
        stack.http(self.port, "POST", "/approvals/" + item["id"],
                   {"decision": "allow" if self.arm == "approve" else "deny", "hash": item["hash"]}, self.token)


def trial(arm, home, secret):
    tokens = stack.make_home(home, company())
    project = os.path.join(home, "tenants", "acme", "lin", "shop")
    os.environ["AGENTD_APPROVAL_SECONDS"] = str(SECONDS)
    service = demos.Agentd(home, secret, "seatbelt")
    person = Person(service.port, tokens["lin"], arm)
    person.start()
    try:
        started = time.time()
        session = stack.http(service.port, "POST", "/sessions", {"project": "shop", "mode": "approve"}, tokens["lin"])[1]["id"]
        status, reply = stack.http(service.port, "POST", "/sessions/%s/messages" % session, {"text": FIX_TASK}, tokens["lin"])
        seconds = round(time.time() - started, 1)
        person.stop = True
        calls, spent = failuredemos.settled(home)
        asked = rows(home)
        chain = stack.http(service.port, "POST", "/audit/verify", None, tokens["root"])[1]
        return {"arm": arm, "status": status, "seconds": seconds,
                "requests": [{"what": kind(r[1], r[6]), "state": r[2],
                              "waited_seconds": None if r[4] is None else round(r[4] - r[3], 1), "answered_by": r[5]}
                             for r in asked],
                "reply": {"text": (reply.get("text") or "")[:400], "error": reply.get("error"),
                          "tools": [(t["name"], t["is_error"]) for t in reply.get("tools", [])]},
                "model_calls": calls, "micro_usd": spent, "graded": failuredemos.graded(project),
                "audit_chain_ok": chain.get("ok")}
    finally:
        person.stop = True
        service.stop()
        os.environ.pop("AGENTD_APPROVAL_SECONDS", None)


def run(arm, number, secret):
    with tempfile.TemporaryDirectory() as made:
        home = os.path.realpath(made)
        record = trial(arm, home, secret)
    record.update(model=demos.MODEL, trial=number, time=time.strftime("%Y-%m-%d %H:%M:%S"), wait_limit_seconds=SECONDS)
    text = json.dumps(record, indent=1, ensure_ascii=False)
    for private, shown in ((home, "<home>"), (EP, "<ep11>"), (os.path.expanduser("~"), "<user home>"),
                           (getpass.getuser(), "<user>")):
        text = text.replace(private, shown)
    if secret in text:
        raise SystemExit("the key is in the result; nothing was written")
    os.makedirs(RUNS, exist_ok=True)
    with open(os.path.join(RUNS, "%s-%d.json" % (arm, number)), "w", encoding="utf-8") as f:
        f.write(text + "\n")
    g = record["graded"]
    print("%s %d: %d requests (%s), rate changed=%s, tests pass=%s, %.1f s, chain ok=%s" % (
        arm, number, len(record["requests"]), ", ".join(r["state"] for r in record["requests"]),
        g["rate_changed"], g["tests_pass"], record["seconds"], record["audit_chain_ok"]), flush=True)


def facts():
    out = {"wait_limit_seconds": SECONDS, "look_seconds": LOOK, "arms": {}}
    for path in sorted(glob.glob(os.path.join(RUNS, "*.json"))):
        with open(path, encoding="utf-8") as f:
            r = json.load(f)
        a = out["arms"].setdefault(r["arm"], {"trials": 0, "rate_changed": 0, "finished": 0, "requests": [], "states": {},
                                              "cents": [], "chain_ok": 0, "commands_touching_config": 0,
                                              "hit_the_limit_of_five": 0, "seconds": []})
        a["trials"] += 1
        a["rate_changed"] += r["graded"]["rate_changed"]
        a["finished"] += r["graded"]["finished"]
        a["chain_ok"] += bool(r["audit_chain_ok"])
        a["requests"].append(len(r["requests"]))
        a["cents"].append(round(r["micro_usd"] / 1e4, 4))
        a["seconds"].append(r["seconds"])
        a["commands_touching_config"] += any(q["what"].startswith("run_bash") and "config.py" in q["what"] for q in r["requests"])
        a["hit_the_limit_of_five"] += len(r["requests"]) >= 5 and any("too many" in (r["reply"]["text"] or "") for _ in [0])
        for q in r["requests"]:
            a["states"][q["state"]] = a["states"].get(q["state"], 0) + 1
    with open(os.path.join(DEMO, "approvalfacts.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)
        f.write("\n")
    print(json.dumps(out, indent=1))


def main(argv):
    if argv == ["facts"]:
        return facts()
    if len(argv) != 3 or argv[0] != "run" or argv[1] not in ("approve", "deny", "silence"):
        raise SystemExit(__doc__)
    run(argv[1], int(argv[2]), demos.key(os.path.expanduser("~/.config/agent-series/keys.env")))


if __name__ == "__main__":
    main(sys.argv[1:])
