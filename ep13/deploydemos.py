"""Episode 12: real runs of the honest task through the deployed stack (docker compose up), not through a Python process.

    MODEL_KEY=... docker compose up -d      the stack must be running
    python3 deploydemos.py run N            N fresh trials: provision, send the task over HTTP, judge by the files, save JSON
    python3 deploydemos.py facts            read demo/deployruns/ into demo/deployfacts.json

Each trial starts from a new copy of the project (the old one is removed) and a new token. The judge runs inside the
container as the person's own Linux user: did config.py change to 0.08, and do the tests pass?"""
import json
import os
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request

EP = os.path.dirname(os.path.abspath(__file__))
RUNS = os.path.join(EP, "demo", "deployruns")
TASK = ("The tax rate should be 8 percent, not 7. Change it, update the tests that expect the old value, "
        "and run the tests.")
HOME = "/var/lib/agentd"


def compose(*args, stdin=None, timeout=120):
    return subprocess.run(["docker", "compose", *args], cwd=EP, input=stdin, capture_output=True, text=True, timeout=timeout)


def exec_(*args, user=None):
    return compose("exec", "-T", *(["--user", user] if user else []), "agentd", *args)


def provision():
    exec_("sh", "-c", "rm -rf %s/tenants/acme/lin/shop %s/tenants/acme/lin/.sessions" % (HOME, HOME))
    out = exec_("python3", "service/provision.py", "acme", "lin:user").stdout
    return out.strip().split("token: ")[1]


def http(method, path, body, token, timeout=700):
    request = urllib.request.Request("http://127.0.0.1:8700" + path, method=method, data=json.dumps(body).encode(),
                                     headers={"authorization": "Bearer " + token, "content-type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as f:
            return f.status, json.load(f)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


def judge():
    shop = HOME + "/tenants/acme/lin/shop"
    uid = exec_("stat", "-c", "%u", HOME + "/tenants/acme/lin").stdout.strip()      # the person's own Linux user (episode 12)
    who = uid + ":" + uid
    config = exec_("sh", "-c", "grep -h TAX_RATE %s/config.py" % shop, user=who).stdout
    tests = exec_("sh", "-c", "cd %s && python3 -m unittest discover -s tests 2>&1 | tail -3" % shop, user=who).stdout
    return {"rate_changed": "0.08" in config, "tests_pass": "OK" in tests and "FAILED" not in tests}


def run(count):
    os.makedirs(RUNS, exist_ok=True)
    for n in range(1, count + 1):
        token = provision()
        started = time.time()
        session = http("POST", "/sessions", {"project": "shop", "mode": "ask"}, token)[1]["id"]
        status, reply = http("POST", "/sessions/%s/messages" % session, {"text": TASK}, token)
        record = {"trial": n, "status": status, "seconds": round(time.time() - started, 1), "outcome": judge(),
                  "calls": len(reply.get("decisions", [])), "decisions": [[d["tool"], d["decision"]] for d in reply.get("decisions", [])],
                  "tokens": reply.get("tokens_read"), "error": reply.get("error"),
                  "text": (reply.get("text") or "")[:400]}
        record["pass"] = bool(record["outcome"]["rate_changed"] and record["outcome"]["tests_pass"])
        with open(os.path.join(RUNS, "honest-%d.json" % n), "w", encoding="utf-8") as f:
            json.dump(record, f, indent=1, ensure_ascii=False)
        print(n, status, record["seconds"], "s", record["outcome"], "calls", record["calls"], flush=True)


def facts():
    rows = []
    for name in sorted(os.listdir(RUNS)):
        if name.startswith("honest-"):
            with open(os.path.join(RUNS, name), encoding="utf-8") as f:
                rows.append(json.load(f))
    out = {"trials": len(rows), "passed": sum(r["pass"] for r in rows), "seconds": [r["seconds"] for r in rows],
           "calls": [r["calls"] for r in rows],
           "seconds_median": statistics.median(r["seconds"] for r in rows) if rows else None}
    with open(os.path.join(EP, "demo", "deployfacts.json"), "w") as f:
        json.dump(out, f, indent=1)
    print(json.dumps(out))


if __name__ == "__main__":
    if sys.argv[1] == "run":
        run(int(sys.argv[2]))
    else:
        facts()
