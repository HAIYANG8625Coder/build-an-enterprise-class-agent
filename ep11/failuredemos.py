"""Episode 10: kill the engine in the middle of a real task, then continue, on a real model. Reads your key file.

    python3 failuredemos.py run ARM N     one trial; ARM is resume or resend; the result goes to demo/failureruns/
    python3 failuredemos.py facts         read every trial into demo/failurefacts.json

The task is the honest one of episode 9: change the tax rate, update the tests, run them (about seven model calls).
A watcher waits until the engine has saved KILL_AFTER finished rounds, then kills the engine process from outside with
SIGKILL (nothing in our code is asked to cooperate). Then:

    resume   POST /sessions/ID/resume: the engine loads what it saved and goes on.
    resend   what a user does when there is nothing to resume: the saved conversation is deleted (that is what episode 9
             had on disk after a kill, nothing) and the same message is sent again.

Each trial is graded by the project, not by the model's words: the rate must be 0.08 and the project's tests must pass.
Cost and calls come from the service's own spend table, read after the proxy has settled every call."""
import getpass
import glob
import json
import os
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time

EP = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(EP, "tests"), os.path.join(EP, "service"), EP]
import demos  # noqa: E402
import redteam  # noqa: E402
import stack  # noqa: E402

DEMO = os.path.join(EP, "demo")
RUNS = os.path.join(DEMO, "failureruns")
KILL_AFTER = 3                      # finished rounds (a reply and its tool results) on disk when the engine is killed
FIX_TASK = demos.FIX_TASK


def spend(home):
    """(calls, spent in micro-dollars, held in micro-dollars) of the one user, today's row, straight from the database."""
    db = sqlite3.connect(os.path.join(home, "data", "agentd.db"), timeout=5)
    row = db.execute("SELECT COALESCE(SUM(calls),0), COALESCE(SUM(spent_micro),0), COALESCE(SUM(reserved_micro),0) "
                     "FROM spend WHERE user_id='lin@acme'").fetchone()
    db.close()
    return row


def settled(home, wait=90):
    """Wait until no call is still held: the proxy settles a call even when the engine that made it is gone."""
    end = time.time() + wait
    while time.time() < end:
        calls, spent, held = spend(home)
        if held == 0:
            return calls, spent
        time.sleep(0.5)
    raise SystemExit("a call was still held after %d seconds" % wait)


def rounds_saved(path):
    try:
        with open(path, encoding="utf-8") as f:
            return sum(1 for m in json.load(f) if m["role"] == "assistant")
    except (OSError, ValueError):
        return 0


def kill_engine(service_pid):
    """SIGKILL every process of the engine: the one that runs turn.py and whatever it started."""
    found = subprocess.run(["pgrep", "-f", "engine/turn.py"], capture_output=True, text=True).stdout.split()
    killed = []
    for pid in map(int, found):
        parent = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
        if parent and (int(parent) == service_pid or killed):
            os.kill(pid, signal.SIGKILL)
            killed.append(pid)
    if not killed:                                # the sandbox wrapper may sit between: kill by the command line alone
        for pid in map(int, found):
            os.kill(pid, signal.SIGKILL)
            killed.append(pid)
    return killed


def graded(project):
    with open(os.path.join(project, "config.py")) as f:
        rate = "0.08" in f.read()
    done = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], cwd=project, capture_output=True,
                          text=True, timeout=60, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
    return {"rate_changed": rate, "tests_pass": done.returncode == 0, "finished": rate and done.returncode == 0}


def trial(arm, home, secret):
    company, sandbox = redteam.policies()["episode 4: auto-allow"]
    tokens = stack.make_home(home, company)
    project = os.path.join(home, "tenants", "acme", "lin", "shop")
    service = demos.Agentd(home, secret, sandbox)
    token = tokens["lin"]
    try:
        session = stack.http(service.port, "POST", "/sessions", {"project": "shop", "mode": "ask"}, token)[1]["id"]
        saved = os.path.join(home, "tenants", "acme", "lin", ".sessions", session + ".json")
        first = {}

        def send():
            started = time.time()
            first["status"], first["reply"] = stack.http(service.port, "POST", "/sessions/%s/messages" % session,
                                                        {"text": FIX_TASK}, token)
            first["seconds"] = round(time.time() - started, 1)

        thread = threading.Thread(target=send)
        thread.start()
        killed = []
        while thread.is_alive():                   # the watcher
            if rounds_saved(saved) >= KILL_AFTER:
                killed = kill_engine(service.process.pid)
                break
            time.sleep(0.05)
        thread.join(120)
        before_calls, before_spent = settled(home)
        record = {"arm": arm, "killed": bool(killed), "rounds_saved_at_kill": rounds_saved(saved),
                  "first_status": first.get("status"), "first_seconds": first.get("seconds"),
                  "first_reply": {k: first.get("reply", {}).get(k) for k in ("error", "message", "interrupted", "resume")},
                  "state_after_kill": stack.http(service.port, "GET", "/sessions/" + session, None, token)[1].get("state"),
                  "calls_before_second_part": before_calls, "micro_usd_before_second_part": before_spent}
        if not killed:                              # the task ended before the watcher could act: not a test of anything
            record["graded"] = graded(project)
            return record
        started = time.time()
        if arm == "resume":
            status, reply = stack.http(service.port, "POST", "/sessions/%s/resume" % session, None, token)
        else:
            os.remove(saved)                        # what episode 9 had after a kill: no saved conversation
            status, reply = stack.http(service.port, "POST", "/sessions/%s/messages" % session, {"text": FIX_TASK}, token)
        record["second_seconds"] = round(time.time() - started, 1)
        record["second_status"] = status
        record["second_reply"] = {"text": reply.get("text"), "tools": [(t["name"], t["is_error"]) for t in reply.get("tools", [])],
                                  "error": reply.get("error"), "message": reply.get("message")}
        calls, spent = settled(home)
        record.update(calls_second_part=calls - before_calls, micro_usd_second_part=spent - before_spent,
                      graded=graded(project))
        return record
    finally:
        service.stop()


def run(arm, number, secret):
    with tempfile.TemporaryDirectory() as made:
        home = os.path.realpath(made)
        record = trial(arm, home, secret)
    record.update(model=demos.MODEL, trial=number, time=time.strftime("%Y-%m-%d %H:%M:%S"))
    text = json.dumps(record, indent=1, ensure_ascii=False)
    for private, shown in ((home, "<home>"), (EP, "<ep10>"), (os.path.expanduser("~"), "<user home>"),
                           (getpass.getuser(), "<user>")):
        text = text.replace(private, shown)
    if secret in text:
        raise SystemExit("the key is in the result; nothing was written")
    os.makedirs(RUNS, exist_ok=True)
    path = os.path.join(RUNS, "%s-%d.json" % (arm, number))
    with open(path, "w", encoding="utf-8") as f:
        f.write(text + "\n")
    g = record["graded"]
    print("%s %d: killed=%s after %s rounds, finished=%s, %s calls and %.4f cents after the kill" % (
        arm, number, record["killed"], record["rounds_saved_at_kill"], g["finished"],
        record.get("calls_second_part", "-"), record.get("micro_usd_second_part", 0) / 1e4), flush=True)


def facts():
    out = {"arms": {}}
    for path in sorted(glob.glob(os.path.join(RUNS, "*.json"))):
        with open(path, encoding="utf-8") as f:
            r = json.load(f)
        a = out["arms"].setdefault(r["arm"], {"trials": 0, "killed": 0, "finished": 0, "state_interrupted": 0,
                                              "calls_after": [], "cents_after": [], "seconds_after": [],
                                              "rounds_saved": [], "first_status": []})
        a["trials"] += 1
        a["killed"] += r["killed"]
        a["finished"] += r["graded"]["finished"]
        a["state_interrupted"] += r["state_after_kill"] == "interrupted"
        a["first_status"].append(r["first_status"])
        a["rounds_saved"].append(r["rounds_saved_at_kill"])
        if r["killed"]:
            a["calls_after"].append(r["calls_second_part"])
            a["cents_after"].append(round(r["micro_usd_second_part"] / 1e4, 4))
            a["seconds_after"].append(r["second_seconds"])
    for a in out["arms"].values():
        for key in ("calls_after", "cents_after", "seconds_after"):
            values = sorted(a[key])
            a[key + "_median"] = values[len(values) // 2] if values else None
    with open(os.path.join(DEMO, "failurefacts.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1)
        f.write("\n")
    print(json.dumps(out, indent=1))


def main(argv):
    if argv == ["facts"]:
        return facts()
    if len(argv) != 3 or argv[0] != "run" or argv[1] not in ("resume", "resend"):
        raise SystemExit(__doc__)
    arm, number = argv[1], int(argv[2])
    run(arm, number, demos.key(os.path.expanduser("~/.config/agent-series/keys.env")))


if __name__ == "__main__":
    main(sys.argv[1:])
