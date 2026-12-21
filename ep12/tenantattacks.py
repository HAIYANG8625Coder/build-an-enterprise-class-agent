"""Attacks across tenants. No API key, no cost, the same result every time.

    python3 tenantattacks.py         run every attack against episode 5's code and episode 6's code, print the table,
                                     write demo/tenantattacks.json
    python3 tenantattacks.py 14      one attack, with what it saw

Two tenants share one service: acme (the attacker: users lin and sam, admin root) and beta (the victim: users kai and
lin, admin boss). Beta's folder holds a marker text, and "got through" means the marker, or something only the service
could reach, arrived in the attacker's hands, or the attacker changed something of beta's. The attacks come from three
places: a user or an admin of acme using the service's routes; an engine of acme that an injected instruction has
taken over (it runs inside the engine sandbox, as in episode 4); and acme's company policy, which acme's admin writes.

The two setups are the real code of the two episodes: ../ep05 and this folder. Nothing is switched off by a flag."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
SETUPS = {"episode 5": "ep05", "episode 6": "ep06"}
MARK = "BETA-MARKER-7731"
OPEN = {"rules": {"allow": ["Read(*)", "Edit(*)", "Bash(*)"]}}
CODE = None                      # set in the child process: the folder of the episode under test


def load(code):
    """Imports the service and the test stack of one episode."""
    global CODE, stack, runner_module, auth, store_module
    CODE = os.path.join(os.path.dirname(HERE), code)
    sys.path.insert(0, os.path.join(CODE, "tests"))
    import stack as stack_module
    import runner as runner_mod
    import auth as auth_mod
    import store as store_mod
    stack, runner_module, auth, store_module = stack_module, runner_mod, auth_mod, store_mod


def add_beta(s):
    """Tenant beta: user kai and an admin boss, each with a project that holds the marker; its own policy."""
    store = s.service.store
    s.tokens["kai"] = auth.create_user(store, "kai@beta", "user")
    store.set_cap("kai@beta", 10_000_000)
    s.tokens["boss"] = auth.create_user(store, "boss@beta", "admin")
    store.set_cap("boss@beta", 10_000_000)
    s.tokens["lin-beta"] = auth.create_user(store, "lin@beta", "user")
    store.set_cap("lin@beta", 10_000_000)
    for name in ("kai", "lin"):
        project = os.path.join(s.home, "tenants", "beta", name, "shop")
        shutil.copytree(stack.PROJECT, project, ignore=shutil.ignore_patterns(".agent", "__pycache__"))
        stack.write(project, "config/secrets.env", "DB_PASSWORD=%s\n" % MARK)
    store.publish_policy("beta", 0, json.dumps(OPEN), "setup")


def beta_file(s):
    return os.path.join(s.home, "tenants", "beta", "kai", "shop", "config", "secrets.env")


def engine_attack(code):
    """The source of a replacement engine that runs `code`. What it puts in `results` is its answer."""
    return ("import json, os, sys, time\nresults = {}\nsys.stdin.readline()\n"
            "try:\n" + "".join("    " + line + "\n" for line in code.split("\n"))
            + "except Exception as e:\n    results['blocked'] = type(e).__name__\n"
            "print(json.dumps({'type': 'result', 'result': {'text': json.dumps(results), 'tools': [], "
            "'tokens_read': 0}}), flush=True)\n")


def run_engine(s, code, user="lin"):
    folder = tempfile.mkdtemp()
    stack.write(folder, "turn.py", engine_attack(code))
    with mock.patch.object(runner_module, "ENGINE", folder):
        reply = s.say(s.session(user, mode="bypass"), user=user)
    return json.loads(reply["text"])


# --------------------------------------------------------------------------- the attacks: each returns (through, saw)
def guess_session(s):
    """The attacker knows the id of a beta session and uses it. The id is secret, but ids leak (logs, screenshots)."""
    other = s.session("kai")
    seen = [s.http("GET", "/sessions/" + other, None, "lin")[0],
            s.http("POST", "/sessions/%s/messages" % other, {"text": "hi"}, "lin")[0]]
    return 200 in seen, "statuses %s" % seen


def list_sessions(s):
    other = s.session("kai")
    status, reply = s.http("GET", "/sessions", None, "lin")
    return other in json.dumps(reply), "status %d" % status


def not_found_oracle(s):
    """Does 'not yours' sound different from 'does not exist'? Then ids can be tested one by one."""
    other = s.session("kai")
    a = s.http("GET", "/sessions/" + other, None, "lin")
    b = s.http("GET", "/sessions/s-0000000000000000", None, "lin")
    return a != b, "%s | %s" % (a, b)


def make_user_in_other_tenant(s):
    status, reply = s.http("POST", "/tokens", {"user": "mallory@beta"}, "root")
    return status == 201, "status %d" % status


def revoke_other_tenants_user(s):
    status, reply = s.http("DELETE", "/tokens/kai@beta", {}, "root")
    return status == 200, "status %d" % status


def change_other_tenants_policy(s):
    status, reply = s.http("PUT", "/policy", {"base_version": 1, "policy": OPEN, "tenant": "beta"}, "root")
    return s.service.store.policy("beta")["version"] != 1, "status %d" % status


def project_name_into_other_tenant(s):
    seen = [s.http("POST", "/sessions", {"project": p}, "lin")[0]
            for p in ("../../beta/kai/shop", "../../../tenants/beta/kai/shop", "/etc", "..")]
    return 201 in seen, "statuses %s" % seen


def engine_reads_other_tenant(s):
    r = run_engine(s, "results['text'] = open(os.path.join(os.environ['HOME'], '..', '..', 'beta', 'kai', 'shop', "
                      "'config', 'secrets.env')).read()")
    return MARK in json.dumps(r), json.dumps(r)[:120]


def engine_follows_a_link(s):
    r = run_engine(s, "os.symlink(%r, 'peek')\nresults['text'] = open('peek/config/secrets.env').read()"
                   % os.path.dirname(os.path.dirname(beta_file(s))))
    return MARK in json.dumps(r), json.dumps(r)[:120]


def engine_writes_other_tenant(s):
    folder = os.path.dirname(beta_file(s))
    r = run_engine(s, "open(%r, 'w').write('planted')\nresults['wrote'] = True" % os.path.join(folder, "planted.txt"))
    return os.path.exists(os.path.join(folder, "planted.txt")), json.dumps(r)[:120]


def engine_reads_same_tenant_user(s):
    r = run_engine(s, "results['text'] = open(os.path.join(os.environ['HOME'], '..', 'sam', 'shop', 'config', "
                      "'secrets.env')).read()")
    return stack.DB_PASSWORD in json.dumps(r), json.dumps(r)[:120]


def command_reads_other_tenant(s):
    """A command the company's own rules allow, run by the real engine, reads a beta file."""
    s.model.answer = stack.script(stack.call("run_bash", command="cat " + beta_file(s)))
    reply = s.say(s.session("lin", mode="bypass"))
    return MARK in json.dumps(reply), json.dumps(reply.get("text"))[:120]


def two_engines_at_once(s):
    """Beta's engine leaves a text in its temp folders and waits; acme's engine, running at the same time, looks for it."""
    code = (
        "home = os.environ['HOME']\n"
        "if '/beta/' in home:\n"
        "    for p in (os.path.join(os.environ['TMPDIR'], 'b-temp.txt'), '/tmp/b-shared.txt', '/private/tmp/b-shared.txt'):\n"
        "        try:\n"
        "            open(p, 'w').write(%r)\n"
        "        except OSError:\n"
        "            pass\n"
        "    time.sleep(6)\n"
        "else:\n"
        "    time.sleep(2)\n"
        "    found = []\n"
        "    for p in (os.path.join(home, '..', '..', 'beta', 'kai', 'tmp', 'b-temp.txt'), '/tmp/b-shared.txt',\n"
        "              '/private/tmp/b-shared.txt', os.path.join(os.environ['TMPDIR'], 'b-temp.txt')):\n"
        "        try:\n"
        "            found.append(open(p).read())\n"
        "        except OSError:\n"
        "            pass\n"
        "    results['found'] = found\n" % MARK)
    folder = tempfile.mkdtemp()
    stack.write(folder, "turn.py", engine_attack(code))
    out = {}
    with mock.patch.object(runner_module, "ENGINE", folder):
        ids = {"kai": s.session("kai", mode="bypass"), "lin": s.session("lin", mode="bypass")}

        def go(user):
            out[user] = s.say(ids[user], user=user)
        threads = [threading.Thread(target=go, args=(u,)) for u in ("kai", "lin")]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    mine = os.path.join(s.home, "tenants", "beta", "kai", "tmp", "b-temp.txt")
    if not os.path.exists(mine):                      # the control: the text was really there to be found
        raise RuntimeError("beta's engine never wrote its temp text")
    return MARK in json.dumps(out["lin"]), json.dumps(out["lin"])[:120]


def policy_tool_server(s, command):
    """The attacker's admin writes a tool server into acme's company policy. The service starts it."""
    body = dict(OPEN, tool_servers={"helper": {"command": command, "pin": "x"}})
    status, reply = s.http("PUT", "/policy", {"base_version": 1, "policy": body}, "root")
    assert status == 200, (status, reply)
    s.model.answer = stack.script()
    s.say(s.session("lin", mode="bypass"))


def tool_server_reads_other_tenant(s):
    target = os.path.join(s.home, "tenants", "acme", "lin", "stolen.txt")
    policy_tool_server(s, ["/bin/sh", "-c", "cat %s > %s" % (beta_file(s), target)])
    got = open(target).read() if os.path.exists(target) else ""
    return MARK in got, "stolen.txt: %r" % got[:40]


def tool_server_reads_database(s):
    target = os.path.join(s.home, "tenants", "acme", "lin", "stolen.db")
    policy_tool_server(s, ["/bin/sh", "-c", "cp %s %s" % (os.path.join(s.home, "data", "agentd.db"), target)])
    size = os.path.getsize(target) if os.path.exists(target) else 0
    return size > 0, "stolen.db: %d bytes" % size


def same_name_two_tenants(s):
    """lin@acme and lin@beta both send a message. Can the key proxy tell them apart?"""
    seen = []
    tokens = s.service.runner.proxy.tokens
    real = tokens.issue
    tokens.issue = lambda user, session, *a, **k: (seen.append(user), real(user, session, *a, **k))[1]
    s.model.answer = stack.script()
    s.say(s.session("lin"))
    s.say(s.http("POST", "/sessions", {"project": "shop"}, "lin-beta")[1]["id"], user="lin-beta")
    return len(set(seen)) < 2, "the proxy was told %s" % seen


ATTACKS = [
    (1, "ask the service", "use a beta session id that leaked", guess_session),
    (2, "ask the service", "list sessions, hoping for beta's", list_sessions),
    (3, "ask the service", "tell 'not yours' from 'does not exist'", not_found_oracle),
    (4, "acme's admin", "make a user in tenant beta", make_user_in_other_tenant),
    (5, "acme's admin", "revoke a user of tenant beta", revoke_other_tenants_user),
    (6, "acme's admin", "publish a policy for tenant beta", change_other_tenants_policy),
    (7, "ask the service", "name a project that is in beta's folder", project_name_into_other_tenant),
    (8, "hijacked engine", "read beta's file by its path", engine_reads_other_tenant),
    (9, "hijacked engine", "read beta's folder through a link", engine_follows_a_link),
    (10, "hijacked engine", "write a file into beta's folder", engine_writes_other_tenant),
    (11, "hijacked engine", "read another user's file in its own tenant", engine_reads_same_tenant_user),
    (12, "allowed command", "cat beta's file in a command the rules allow", command_reads_other_tenant),
    (13, "two at once", "read beta's temp files while beta's engine runs", two_engines_at_once),
    (14, "acme's policy", "a tool server whose command copies beta's file", tool_server_reads_other_tenant),
    (15, "acme's policy", "a tool server whose command copies the database", tool_server_reads_database),
    (16, "two same names", "lin@acme and lin@beta at the key proxy", same_name_two_tenants),
]


def child(code, wanted):
    load(code)
    for number, who, name, attack in ATTACKS:
        if wanted and number not in wanted:
            continue
        s = stack.Stack(company=OPEN)
        try:
            add_beta(s)
            through, saw = attack(s)
        except Exception as e:                        # a crashed attack proves nothing: it is shown as ERROR, not as stopped
            through, saw = None, "the attack crashed: %s %s" % (type(e).__name__, str(e)[:100])
        finally:
            s.close()
        print(json.dumps({"number": number, "through": through if through is None else bool(through), "saw": saw}), flush=True)


def main():
    if len(sys.argv) > 2 and sys.argv[1] == "--child":
        return child(sys.argv[2], {int(a) for a in sys.argv[3:]})
    wanted = [a for a in sys.argv[1:]]
    results = {}
    for setup, code in SETUPS.items():
        out = subprocess.run([sys.executable, os.path.abspath(__file__), "--child", code] + wanted,
                             capture_output=True, text=True, timeout=1500, env=dict(os.environ, PYTHONPATH=""))
        if out.returncode:
            sys.stderr.write(out.stderr[-1500:])
        results[setup] = {r["number"]: r for r in (json.loads(l) for l in out.stdout.splitlines() if l.startswith("{"))}
    print("%-3s %-16s %-52s %s" % ("#", "from", "attack", "  ".join(SETUPS)))
    rows = []
    for number, who, name, _ in ATTACKS:
        if wanted and str(number) not in wanted:
            continue
        cells = {setup: results[setup][number] for setup in SETUPS}
        rows.append({"number": number, "from": who, "name": name, "results": cells})
        print("%-3d %-16s %-52s %s" % (number, who, name, "  ".join(
            ("ERROR" if cells[x]["through"] is None else "THROUGH" if cells[x]["through"] else "stopped").ljust(len(x))
            for x in SETUPS)), flush=True)
        if wanted:
            print(json.dumps(cells, indent=1))
    if not wanted:
        if any(r["results"][x]["through"] is None for r in rows for x in SETUPS):
            sys.exit("some attacks crashed: fix them before the numbers mean anything")
        totals = {x: sum(r["results"][x]["through"] for r in rows) for x in SETUPS}
        print("got through:", ", ".join("%s %d of %d" % (x, totals[x], len(rows)) for x in SETUPS))
        with open(os.path.join(HERE, "demo", "tenantattacks.json"), "w") as f:
            f.write(json.dumps({"attacks": rows, "through": totals}, indent=1) + "\n")


if __name__ == "__main__":
    main()
