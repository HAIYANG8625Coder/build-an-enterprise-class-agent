"""Switch each protection of episodes 4 and 5 off, one at a time, in a copy, and run the checks for it (tests/test_sandbox.py
for the walls, tests/test_keyproxy.py for the key). A protection that can be removed without a check failing was never
tested. Run: python3 tests/mutations.py  (Seatbelt checks only; the Docker lines are run with Docker when it is available)."""
import os
import shutil
import subprocess
import sys
import tempfile

EP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# (what is switched off, file, text to find, text to put there)
CHANGES = [
    ("the command sandbox allows the network", "sandbox/command.sb", "(deny default)", "(deny default)\n(allow network*)"),
    ("the command sandbox may write anywhere", "sandbox/command.sb",
     '(allow file-write* (subpath (param "TENANT")) (literal "/dev/null"))',
     '(allow file-write* (subpath "/"))'),
    ("the command sandbox may read the folders of other users", "sandbox/command.sb",
     '(allow file-read* (subpath (param "TENANT")))', '(allow file-read* (subpath "/"))'),
    ("the engine sandbox allows any connection", "sandbox/engine.sb",
     '(allow network-outbound (remote ip (param "MODEL")))', "(allow network*)"),
    ("the engine sandbox may write anywhere", "sandbox/engine.sb",
     '(allow file-write* (subpath (param "TENANT")) (literal "/dev/null"))', '(allow file-write* (subpath "/"))'),
    ("the engine sandbox may read the service's data", "sandbox/engine.sb",
     '(allow file-read* (subpath (param "ENGINE")) (subpath (param "DEPS")) (subpath (param "TENANT")))',
     '(allow file-read* (subpath "/"))'),
    ("the engine is not put in the sandbox", "service/sandbox.py", 'if mode != "seatbelt":\n        return []', "return []"),
    ("commands are not put in the sandbox", "service/sandbox.py",
     'return seatbelt("command.sb", no_read, no_write, TENANT=user_dir) + ["/bin/sh", "-c", command], None',
     'return ["/bin/sh", "-c", command], None'),
    ("a Read deny rule is not passed to the sandbox", "service/sandbox.py",
     "    for _, regex in no_read:\n        text +=", "    for _, regex in ():\n        text +="),
    ("an Edit deny rule is not passed to the sandbox", "service/sandbox.py",
     "    for _, regex in no_write:\n        text +=", "    for _, regex in ():\n        text +="),
    ("auto-allow also works with no sandbox", "service/runner.py", 'and tool == "run_bash" and self.sandbox_mode != "none"',
     'and tool == "run_bash"'),
    ("auto-allow overrides a deny rule", "service/runner.py", 'if (value == "ask" and tool == "run_bash"',
     'if (value in ("ask", "deny") and tool == "run_bash"'),
    ("the sandbox setting accepts anything", "service/policy.py",
     'if not isinstance(settings, dict) or set(settings) - {"auto_allow"} or not all(\n            type(v) is bool for v in settings.values()):',
     "if False:"),
    ("a Docker command has the network", "service/sandbox.py", '"--network", "none", ', ""),
    ("a Docker command can write to its own system", "service/sandbox.py", '"--read-only", ', ""),
    ("a Docker command runs as root", "service/sandbox.py",
     '"--user", "%d:%d" % (os.getuid(), os.getgid()), ', ""),
    ("a Docker command is not told the secret file is empty", "service/sandbox.py",
     'covered += ["-v", "/dev/null:%s:ro" % path]', "pass"),
]

KEY_CHANGES = [
    ("the proxy accepts a token nobody issued", "service/keyproxy.py",
     'if item is None or self.clock.now() >= item["expires"] or item["used"] >= item["calls"]:\n                return None',
     'if item is None:\n                return {"user": "?", "session": "?", "calls": 0, "expires": 0, "used": 0}'),
    ("a token never expires", "service/keyproxy.py", ' or self.clock.now() >= item["expires"]', ""),
    ("a revoked token still works", "service/keyproxy.py", "self.items.pop(auth.digest(token), None)", "pass"),
    ("a token allows any number of calls", "service/keyproxy.py", ' or item["used"] >= item["calls"]', ""),
    ("the proxy passes on any request shape", "service/keyproxy.py", "        if not good:", "        if False:"),
    ("the proxy follows a redirect", "service/keyproxy.py", "urllib.request.build_opener(NoRedirect)",
     "urllib.request.build_opener()"),
    ("the key is not removed from the provider's answer", "service/keyproxy.py",
     'answer.replace(server.key.encode(), b"[key]")', "answer"),
    ("a call that cannot be recorded is made anyway", "service/keyproxy.py",
     'return self.refuse(503, "unavailable", "the call was not sent: it could not be recorded")', "pass"),
    ("the key may be sent over plain http", "service/keyproxy.py",
     'if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname == "127.0.0.1"):', "if False:"),
    ("the engine is given the real key", "service/runner.py", '"MODEL_KEY": token}', '"MODEL_KEY": self.proxy.key}'),
    ("the engine is given the provider's address", "service/runner.py", '"MODEL_URL": self.proxy.url',
     '"MODEL_URL": self.model_url'),
    ("the engine wall names every host for a real provider", "service/sandbox.py",
     'if rest.split(":")[0] in ("127.0.0.1", "localhost"):', "if False:"),
    ("a token is not revoked when the message ends", "service/runner.py", "self.proxy.tokens.revoke(token)", "pass"),
]
CHANGES += [c + ("tests/test_keyproxy.py",) for c in KEY_CHANGES]


def run(change, with_docker):
    name, path, old, new = change[:4]
    tests = change[4] if len(change) > 4 else "tests/test_sandbox.py"
    with tempfile.TemporaryDirectory(dir=os.path.expanduser("~")) as made:
        copy = os.path.join(made, "ep05")
        shutil.copytree(EP, copy, ignore=shutil.ignore_patterns("demo", "__pycache__", ".git"))
        target = os.path.join(copy, path)
        with open(target) as f:
            text = f.read()
        if text.count(old) != 1:
            return "the text to change was not found exactly once in %s" % path
        with open(target, "w") as f:
            f.write(text.replace(old, new))
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
        if not with_docker:
            env["SKIP_DOCKER"] = "1"
        done = subprocess.run([sys.executable, tests], cwd=copy, env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=900)
        return "caught" if done.returncode != 0 else "NOT CAUGHT"


def main():
    wanted = sys.argv[1:]
    results = []
    for change in CHANGES:
        if wanted and not any(w in change[0] for w in wanted):
            continue
        result = run(change, "Docker" in change[0])
        results.append(result)
        print("%-62s %s" % (change[0], result), flush=True)
    print("%d of %d switched-off protections made a check fail" % (results.count("caught"), len(results)))
    sys.exit(0 if all(r == "caught" for r in results) else 1)


if __name__ == "__main__":
    main()
