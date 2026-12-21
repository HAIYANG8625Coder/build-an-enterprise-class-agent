"""Episode 12: kill the whole container in the middle of a task, start it again, resume. Does the work survive the move?

    python3 restartdemos.py run N     N trials against the running stack (docker compose up); one JSON each in demo/restartruns/
    python3 restartdemos.py facts     demo/restartfacts.json

A trial: fresh project, send the tax task, 2.5 seconds later `docker kill` the service container (a power cut: no goodbye,
no cleanup), `docker compose up -d`, wait for /health, read the session (state must say it was cut off), POST /resume,
then judge by the files (rate 0.08, tests pass) and verify the audit chain."""
import json
import os
import statistics
import subprocess
import sys
import threading
import time

import deploydemos as d

RUNS = os.path.join(d.EP, "demo", "restartruns")


def wait_health(seconds=60):
    end = time.time() + seconds
    while time.time() < end:
        try:
            if d.http("GET", "/health", {}, "x", timeout=3)[0] == 200:
                return True
        except Exception:
            time.sleep(0.5)
    return False


def run(count):
    os.makedirs(RUNS, exist_ok=True)
    for n in range(1, count + 1):
        token = d.provision()
        session = d.http("POST", "/sessions", {"project": "shop", "mode": "ask"}, token)[1]["id"]
        first = {}
        def send():
            try:
                first.update(zip(("status", "reply"), d.http("POST", "/sessions/%s/messages" % session, {"text": d.TASK}, token)))
            except Exception as e:                      # the connection is cut when the container is killed: that is the test
                first["cut"] = type(e).__name__
        thread = threading.Thread(target=send)
        started = time.time()
        thread.start()
        time.sleep(2.5)
        d.compose("kill", "agentd")
        thread.join(timeout=30)
        d.compose("up", "-d")
        back = wait_health()
        down = round(time.time() - started, 1)
        state = d.http("GET", "/sessions/%s" % session, {}, token)[1].get("state") if back else None
        t = time.time()
        status, reply = d.http("POST", "/sessions/%s/resume" % session, {}, token) if back else (None, {})
        outcome = d.judge()
        root = d.exec_("python3", "-c", "print(1)").returncode            # the container is alive again
        record = {"trial": n, "killed_reply": first.get("status") or first.get("cut"), "back": back, "state_after_restart": state,
                  "resume_status": status, "resume_seconds": round(time.time() - t, 1), "outcome": outcome,
                  "pass": bool(outcome["rate_changed"] and outcome["tests_pass"]), "alive": root == 0}
        with open(os.path.join(RUNS, "kill-%d.json" % n), "w") as f:
            json.dump(record, f, indent=1)
        print(n, record, flush=True)


def facts():
    rows = [json.load(open(os.path.join(RUNS, x))) for x in sorted(os.listdir(RUNS)) if x.startswith("kill-")]
    out = {"trials": len(rows), "passed": sum(r["pass"] for r in rows), "came_back": sum(r["back"] for r in rows),
           "state_after_restart": sorted(set(str(r["state_after_restart"]) for r in rows)),
           "resume_seconds_median": statistics.median(r["resume_seconds"] for r in rows)}
    json.dump(out, open(os.path.join(d.EP, "demo", "restartfacts.json"), "w"), indent=1)
    print(json.dumps(out))


if __name__ == "__main__":
    run(int(sys.argv[2])) if sys.argv[1] == "run" else facts()
