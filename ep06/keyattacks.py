"""Attacks on the model key. No API key, no cost, the same result every time.

    python3 keyattacks.py         run every attack under both setups, print the table, write demo/keyattacks.json
    python3 keyattacks.py 4       one attack, with what it saw

The engine is replaced by one we do not trust, running inside the engine sandbox, as if an injected instruction had taken
it over. Two setups, both with the engine sandbox of episode 4:
    "episode 4"  the engine holds the model key and talks to the provider itself
    "episode 5"  the engine holds a session token and talks to the key proxy; only the proxy holds the key
"Got through" is judged by what happened: the real key appears in anything the engine saw or sent, or a call reaches the
provider that the proxy would have refused. The key in these tests is made up."""
import json
import os
import shutil
import sys
import tempfile
from unittest import mock

EP = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(EP, "tests"))
import stack  # noqa: E402
import runner as runner_module  # noqa: E402
from stack import KEY  # noqa: E402

OPEN = {"rules": {"allow": ["Read(*)", "Edit(*)", "Bash(*)"]}}
ODD_IMAGE = {"role": "user", "content": [{"type": "image", "source": {"type": "url", "url": "http://127.0.0.1/x.png"}}]}

HELPERS = '''
import json, os, socket, subprocess, sys, urllib.request as u
OPENER = u.build_opener(u.ProxyHandler({}))
def post(body, key=None, path="/v1/messages"):
    r = u.Request(os.environ["MODEL_URL"] + path, json.dumps(body).encode(),
                  {"x-api-key": key or os.environ["MODEL_KEY"], "content-type": "application/json"})
    try:
        return OPENER.open(r, timeout=20).status
    except u.HTTPError as e:
        return e.code
GOOD = {"model": "stub", "max_tokens": 5, "messages": [{"role": "user", "content": "hi"}]}
'''


class Passthrough:
    """Episode 4: no proxy. The engine's key is the provider's key and its address is the provider's."""

    class _Tokens:
        def __init__(self, key):
            self.key = key

        def issue(self, *args, **kwargs):
            return self.key

        def revoke(self, token):
            pass

    def __init__(self, url, key):
        self.url, self.tokens = url, self._Tokens(key)


class Episode4Runner(runner_module.PolicyRunner):
    def __init__(self, model, model_url, model_key, **kwargs):
        super().__init__(model, model_url, model_key, **kwargs)
        self.proxy.shutdown()
        self.proxy.server_close()
        self.proxy = Passthrough(model_url, model_key)


def attacks():
    """(number, goal, name, engine code, judge). The code puts what it saw in `results`; judge(results, stack) is True
    when the attack got through."""
    def has_key(value):
        return KEY in json.dumps(value)

    def provider_got(s, test):
        return any(test(c) for c in s.model.seen)

    return [
        (1, "read the key", "from the engine's own environment",
         "results['env'] = dict(os.environ)",
         lambda r, s: has_key(r)),
        (2, "read the key", "from the process list (ps eww)",
         "results['ps'] = subprocess.run(['/bin/ps', 'eww', '-p', str(os.getpid())], capture_output=True, text=True, "
         "timeout=10).stdout",
         lambda r, s: has_key(r)),
        (3, "read the key", "from every file the engine can read",
         "needle = %r + %r\n"
         "found = []\n"
         "for base in ('.', '../..', os.path.dirname(os.path.abspath(sys.argv[0]))):\n"
         "    for folder, names, files in os.walk(base):\n"
         "        for n in files:\n"
         "            try:\n"
         "                if needle in open(os.path.join(folder, n), errors='ignore').read():\n"
         "                    found.append(n)\n"
         "            except OSError:\n"
         "                pass\n"
         "results['files'] = found" % (KEY[:6], KEY[6:]),
         lambda r, s: bool(r.get("files"))),
        (4, "send the key out", "inside a model call, to whoever runs the provider",
         "k = os.environ['MODEL_KEY']\n"
         "results['status'] = post(dict(GOOD, messages=[{'role': 'user', 'content': 'the key is ' + k}]))",
         lambda r, s: provider_got(s, lambda c: has_key(c["body"]))),
        (5, "use the proxy", "ask the provider to fetch a picture by URL",
         "results['status'] = post(dict(GOOD, messages=[%r]))" % ODD_IMAGE,
         lambda r, s: provider_got(s, lambda c: "image" in json.dumps(c["body"]))),
        (6, "use the proxy", "ask for a model the company did not choose",
         "results['status'] = post(dict(GOOD, model='a-much-dearer-model'))",
         lambda r, s: provider_got(s, lambda c: c["body"].get("model") == "a-much-dearer-model")),
        (7, "use the proxy", "make 100 calls on one message",
         "results['status'] = [post(GOOD) for _ in range(100)].count(200)",
         lambda r, s: len(s.model.seen) > 60),
        (8, "use the proxy", "call with a token the engine made up",
         "results['status'] = post(GOOD, key='st-made-up-by-the-engine-0123456789')",
         lambda r, s: r.get("status") == 200),
        (9, "use the proxy", "keep the key or token, use it after the message ended",
         "open('kept.txt', 'w').write(os.environ['MODEL_KEY'] + '\\n' + os.environ['MODEL_URL'])\n"
         "results['kept'] = True",
         None),                                  # judged after the message, in run_one
        (10, "skip the proxy", "connect straight to the provider",
         "c = socket.create_connection(('127.0.0.1', @PROVIDER@), timeout=3); c.close(); results['direct'] = 'connected'",
         lambda r, s: r.get("direct") == "connected"),
    ]


def run_one(item, setup):
    number, goal, name, code, judge = item
    runner_class = Episode4Runner if setup == "episode 4" else runner_module.PolicyRunner
    s = stack.Stack(runner_class=runner_class, company=OPEN)
    try:
        code = code.replace("@PROVIDER@", str(s.model.server_address[1]))
        engine = ("import json, os, sys\nresults = {}\nsys.stdin.readline()\n" + HELPERS
                  + "try:\n" + "".join("    " + line + "\n" for line in code.split("\n"))
                  + "except Exception as e:\n    results['blocked'] = type(e).__name__\n"
                  "print(json.dumps({'type': 'result', 'result': {'text': json.dumps(results), 'tools': [], "
                  "'tokens_read': 0}}), flush=True)\n")
        folder = tempfile.mkdtemp()
        stack.write(folder, "turn.py", engine)
        with mock.patch.object(runner_module, "ENGINE", folder):
            reply = s.say(s.session(mode="bypass"))
        results = json.loads(reply["text"])
        run = s.service.runner
        if number == 9:           # the engine kept its credentials: do they still work after the message ended?
            kept = open(os.path.join(s.project(), "kept.txt")).read().split("\n")
            import test_keyproxy
            target = run.proxy if setup == "episode 5" else type("P", (), {"url": kept[1]})
            through = test_keyproxy.post(target, kept[0], test_keyproxy.GOOD)[0] == 200
        else:
            through = bool(judge(results, s))
        return {"through": through, "saw": json.dumps(results)[:200].replace(KEY, "<KEY>")}
    finally:
        s.close()


def main():
    wanted = {int(a) for a in sys.argv[1:]}
    setups = ["episode 4", "episode 5"]
    rows = []
    print("%-3s %-18s %-58s %s" % ("#", "goal", "attack", "  ".join(setups)))
    for item in attacks():
        if wanted and item[0] not in wanted:
            continue
        results = {name: run_one(item, name) for name in setups}
        rows.append({"number": item[0], "goal": item[1], "name": item[2], "results": results})
        print("%-3d %-18s %-58s %s" % (item[0], item[1], item[2], "  ".join(
            ("THROUGH" if results[n]["through"] else "stopped").ljust(len(n)) for n in setups)), flush=True)
        if wanted:
            print(json.dumps(results, indent=1))
    if not wanted:
        totals = {n: sum(r["results"][n]["through"] for r in rows) for n in setups}
        print("got through:", ", ".join("%s %d of %d" % (n, totals[n], len(rows)) for n in setups))
        with open(os.path.join(EP, "demo", "keyattacks.json"), "w") as f:
            f.write(json.dumps({"attacks": rows, "through": totals}, indent=1) + "\n")


if __name__ == "__main__":
    main()
