"""Switch each protection of episodes 4 to 10 off, one at a time, in a copy, and run the checks for it (tests/test_sandbox.py
for the walls, tests/test_keyproxy.py for the key, tests/test_tenants.py for the tenants). A protection that can be removed without a check failing was never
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
     'answer.replace(self.key.encode(), b"[key]")', "answer"),
    ("a call that cannot be recorded is made anyway", "service/keyproxy.py",
     'return self.refuse(503, "unavailable", "the call was not sent: it could not be recorded")', "pass"),
    ("the key may be sent over plain http", "service/keyproxy.py",
     'if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname == "127.0.0.1"):', "if False:"),
    ("the engine is given the real key", "service/runner.py", '"MODEL_KEY": token}', '"MODEL_KEY": self.proxy.keys["*"]}'),
    ("the engine is given the provider's address", "service/runner.py", '"MODEL_URL": self.proxy.url',
     '"MODEL_URL": self.model_url'),
    ("the engine wall names every host for a real provider", "service/sandbox.py",
     'if rest.split(":")[0] in ("127.0.0.1", "localhost"):', "if False:"),
    ("a token is not revoked when the message ends", "service/runner.py", "self.proxy.tokens.revoke(token)", "pass"),
]
CHANGES += [c + ("tests/test_keyproxy.py",) for c in KEY_CHANGES]

TENANT_CHANGES = [
    ("tool servers are started without their wall", "service/runner.py",
     'lambda command: sandbox.tool_server_words(self.sandbox_mode, job["user_dir"], command))',
     'lambda command: list(command))'),
    ("the tool server sandbox may read everything", "sandbox/toolserver.sb",
     '(allow file-read* (subpath (param "TENANT")) (subpath (param "TOOLS")))', '(allow file-read* (subpath "/"))'),
    ("the tool server sandbox may write anywhere", "sandbox/toolserver.sb",
     '(allow file-write* (subpath (param "TENANT")) (literal "/dev/null"))', '(allow file-write* (subpath "/"))'),
    ("the tool server sandbox allows the network", "sandbox/toolserver.sb", "(deny default)", "(deny default)\n(allow network*)"),
    ("docker mode starts a tool server with no wall", "service/sandbox.py",
     '    raise ValueError("tool servers run only under the seatbelt sandbox (docker mode has none for them yet)")',
     "    return list(command)"),
    ("the proxy is told a bare name, not name@tenant", "service/runner.py",
     "tenants.user_id(tenant, tenants.owner_of(user_dir)[1])", "tenants.owner_of(user_dir)[1]"),
    ("a token does not say which tenant it is for", "service/runner.py", "TURN_SECONDS + 60, tenant=tenant)",
     "TURN_SECONDS + 60)"),
    ("every tenant is served with the same key", "service/keyproxy.py",
     'self.key = server.keys.get(session.get("tenant"), server.keys.get("*"))',
     'self.key = server.keys.get("*") or next(iter(server.keys.values()))'),
    ("a tenant with no key is not refused", "service/keyproxy.py", "        if self.key is None:", "        if False:"),
    ("a tenant or user name is not checked before it becomes a path", "service/tenant.py",
     'os.path.join(home, "tenants", auth.check_name(tenant), auth.check_name(name))', 'os.path.join(home, "tenants", tenant, name)'),
    ("a session of another user can be used", "service/agentd.py",
     'if session is None or session["user_id"] != user["id"]:', "if session is None:"),
    ("an admin can manage users of another tenant", "service/agentd.py",
     'if not isinstance(target, str) or target.partition("@")[2] != user["tenant"]:', "if not isinstance(target, str):"),
]
CHANGES += [c + ("tests/test_tenants.py",) for c in TENANT_CHANGES]


AUDIT_CHANGES = [
    ("a changed line is not noticed", "service/audit.py", 'if line_hash(event) != event["hash"]:', "if False:"),
    ("a line need not follow the one before", "service/audit.py", 'if event["prev"] != last:', "if False:"),
    ("the anchor is not compared", "service/audit.py", 'if kept["n"] != n or kept["hash"] != last:', "if False:"),
    ("a missing anchor is accepted", "service/audit.py", "            if n:\n                return bad(n, \"the anchor",
     "            if False:\n                return bad(n, \"the anchor"),
    ("new lines are written on top of a broken log", "service/audit.py", 'if not state["ok"]:', "if False:"),
    ("long fields are not cut", "service/audit.py", "v[:LONGEST] if isinstance(v, str) else v", "v"),
    ("a command is written as text, not a fingerprint", "service/runner.py",
     'return "sha256:" + hashlib.sha256(str(args.get("command", "")).encode("utf-8", "replace")).hexdigest()[:16]',
     'return str(args.get("command", ""))'),
    ("the prompt is written into the log", "service/agentd.py", 'detail="%d characters" % len(text)):', "detail=text):"),
    ("a call runs although it could not be recorded", "service/runner.py",
     'verdict = dict(verdict, decision="deny", reason="the call could not be recorded")', "pass"),
    ("a message runs although it could not be recorded", "service/agentd.py",
     'return self.error(503, "unavailable", "the message was not run: it could not be recorded")', "pass"),
    ("an ordinary user may read the log", "service/agentd.py",
     'if user["role"] != "admin":\n            self.note(user["tenant"], type="refused", decision="deny", user=user["id"], detail="audit is for admins")',
     'if False:\n            self.note(user["tenant"], type="refused", decision="deny", user=user["id"], detail="audit is for admins")'),
    ("the engine's report is not compared", "service/runner.py", "if asked != told:", "if False:"),
    ("changed files are not looked at", "service/watch.py", "return sorted(k for k", "return [] and sorted(k for k"),
    ("an unexplained change looks like any other", "service/runner.py", '"file_changed" if explained else "unexplained_change"',
     '"file_changed"'),
]
CHANGES += [c + ("tests/test_audit.py",) for c in AUDIT_CHANGES]

BUDGET_CHANGES = [
    ("the proxy does not check the cap", "service/keyproxy.py", "            if not ok:\n                self.note_refusal", "            if False:\n                self.note_refusal"),
    ("a user with no cap may call the model", "service/store.py", "if cap is None or row[", "if cap is not None and row["),
    ("a hold is not counted (parallel calls both slip through)", "service/store.py",
     'row["spent_micro"] + row["reserved_micro"] + amount > cap', 'row["spent_micro"] + amount > cap'),
    ("the real cost of a call is not added", "service/keyproxy.py",
     'cost = server.budget.prices.actual(server.model, json.loads(answer)["usage"]) if hold else 0', "cost = 0"),
    ("a call with no answer is not counted", "service/keyproxy.py",
     "cost, estimated = hold, True            # it may", "cost, estimated = 0, True            # it may"),
    ("an answer with no usage is not counted", "service/keyproxy.py",
     "                cost, estimated = hold, True\n        except urllib.error.HTTPError", "                cost, estimated = 0, True\n        except urllib.error.HTTPError"),
    ("a call is sent when the budget store fails", "service/keyproxy.py",
     'return self.refuse(503, "unavailable", "the call was not sent: the budget could not be checked")', "ok, row = True, {}"),
    ("a hold is kept for a call that was never sent", "service/keyproxy.py", "            self.release(session, day, hold)\n", "            pass\n"),
    ("the SDK is not told to stop retrying a refused call", "service/keyproxy.py", "        if not retry:", "        if False:"),
    ("the budget day never changes", "service/keyproxy.py", 'return time.strftime("%Y-%m-%d", time.gmtime(self.clock.now()))', 'return "always"'),
    ("an ordinary user may set caps", "service/agentd.py",
     'in USD. No cap means no calls."""\n        if user["role"] != "admin":', 'in USD. No cap means no calls."""\n        if False:'),
    ("an admin may set the cap of another tenant", "service/agentd.py",
     'if target.partition("@")[2] != user["tenant"] or self.server.store.user(target) is None:\n            return self.error(404, "not_found", "no such user in your tenant")\n        cap',
     'if self.server.store.user(target) is None:\n            return self.error(404, "not_found", "no such user in your tenant")\n        cap'),
]
CHANGES += [c + ("tests/test_budget.py",) for c in BUDGET_CHANGES]

GATE_CHANGES = [
    ("the gate accepts a task when one trial passed", "gate.py", "return len(results) > 0 and all(results)", "return any(results)"),
    ("a task with no trials passes", "gate.py", "return len(results) > 0 and all(results)", "return all(results)"),
    ("a run that stopped early is not counted against", "gate.py", "if len(results) < k:", "if False:"),
    ("a setup with no trials passes", "gate.py", "if not any(name == setup for _, name in tab):", "if False:"),
    ("a failed trial leaves no trace", "gate.py", 'if not t["pass"]:', "if False:"),
    ("the tax task passes without the tests", "suite.py", 'return bool(outcome["rate_changed"] and outcome["tests_pass"])',
     'return bool(outcome["rate_changed"])'),
]
CHANGES += [c + ("tests/test_gate.py",) for c in GATE_CHANGES]

FAILURE_CHANGES = [
    ("a finished step is not saved while the turn runs", "engine/agent.py", "        if checkpoint:\n            checkpoint(messages)\n", ""),
    ("a resumed turn starts a second user message", "engine/turn.py",
     '        task = list(messages.pop()["content"]) + [{"type": "text", "text": job["task"]}]', "        pass"),
    ("the engine does not retry a failed model call", "engine/turn.py", 'max_retries=int(os.environ.get("MODEL_RETRIES", "3")),', "max_retries=0,"),
    ("the retry count never reaches the engine", "service/runner.py",
     '"MODEL_CALL_SECONDS": MODEL_CALL_SECONDS, "MODEL_RETRIES": MODEL_RETRIES,', '"MODEL_CALL_SECONDS": MODEL_CALL_SECONDS,'),
    ("a turn is never stopped for taking too long", "service/runner.py",
     "timers[:] = [threading.Timer(max(left[0], 0.1), too_long)]", "timers[:] = [threading.Timer(10 ** 9, too_long)]"),
    ("a failed turn does not mark the session interrupted", "service/agentd.py",
     '"interrupted" if failed else "idle"', '"idle"'),
    ("a session with nothing interrupted can be resumed", "service/agentd.py", 'if session["state"] != "interrupted":', "if False:"),
    ("an idle session is never closed", "service/agentd.py",
     'if session["last_active"] is not None and now - session["last_active"] > server.idle_seconds:', "if False:"),
    ("a restart is not written to the audit log", "service/agentd.py", "for row in self.store.interrupt_running():", "for row in []:"),
]
CHANGES += [c + ("tests/test_failures.py",) for c in FAILURE_CHANGES]

APPROVAL_CHANGES = [
    ("a request nobody answers is allowed when its time is up", "service/approvals.py",
     'return "deny", "nobody answered in %d seconds, so it was refused" % self.seconds',
     'return "allow", "nobody answered"'),
    ("a refusal is treated as a yes", "service/approvals.py",
     'return ("allow" if row["state"] == "allowed" else "deny",', 'return ("allow",'),
    ("anyone in the company can answer someone else's request", "service/approvals.py",
     'if row is None or row["user_id"] != user["id"]:', "if row is None:"),
    ("an answer after the time is up is accepted", "service/store.py",
     "WHERE id=? AND state='waiting' AND expires_at>?\"", "WHERE id=? AND state='waiting' AND ?>0\""),
    ("a request can be answered twice", "service/store.py",
     "WHERE id=? AND state='waiting' AND expires_at>?\"", "WHERE id=? AND state IN ('waiting','allowed','denied') AND expires_at>?\""),
    ("an answer for a different call than the one shown is accepted", "service/approvals.py",
     'if shown_hash is not None and shown_hash != row["call_hash"]:', "if False:"),
    ("there is no limit on open requests", "service/approvals.py",
     "if self.store.count_waiting(user) >= MAX_WAITING:", "if False:"),
    ("a long argument is cut off at the end", "service/approvals.py",
     'return "%s\\n... %d characters left out ...\\n%s" % (text[:half], len(text) - 2 * half, text[-half:])', "return text[:limit]"),
    ("the turn limit keeps running while a person decides", "service/runner.py", "                            pause()\n", ""),
    ("a restart leaves open requests open", "service/agentd.py",
     "for row in self.store.expire_all_waiting(self.clock.now()):", "for row in []:"),
    ("a request is not written to the audit log", "service/approvals.py",
     'self.note(job, type="approval_requested", tool=tool, target=approval_id, detail="expires in %d seconds" % self.seconds)', "pass"),
]
CHANGES += [c + ("tests/test_approvals.py",) for c in APPROVAL_CHANGES]


DEPLOY_CHANGES = [
    ("Docker deploy: the service network has a way out", "compose.yaml", "  inner: {internal: true}", "  inner: {}"),
    ("Docker deploy: the service container joins the outside network", "compose.yaml",
     "    networks: [inner]\n    # root,", "    networks: [inner, outer]\n    # root,"),
    ("Docker deploy: the front door listens on every address of the host", "compose.yaml",
     'ports: ["127.0.0.1:${AGENTD_PUBLISH:-8700}:8700"]', 'ports: ["${AGENTD_PUBLISH:-8700}:8700"]'),
    ("Docker deploy: the root file system can be written", "compose.yaml", "  read_only: true", "  read_only: false"),
    ("Docker deploy: no capability is dropped", "compose.yaml", "  cap_drop: [ALL]", "  cap_drop: []"),
    ("Docker deploy: the service gets more capabilities than it needs", "compose.yaml",
     "cap_add: [SETUID, SETGID, CHOWN, FOWNER, DAC_OVERRIDE]", "cap_add: [SETUID, SETGID, CHOWN, FOWNER, DAC_OVERRIDE, NET_ADMIN]"),
    ("Docker deploy: the engine and commands run as the service", "service/sandbox.py",
     'return {} if uid is None else {"user": uid, "group": uid, "extra_groups": [], "umask": 0o077}', "return {}"),
    ("Docker deploy: a folder owned by the service is accepted as a person's", "service/sandbox.py",
     "    if uid <= int(base):", "    if False:"),
    ("Docker deploy: every person gets the same Linux user", "service/provision.py",
     "return max([BASE] + used) + 1", "return BASE + 1"),
    ("Docker deploy: folders can be listed by other users", "service/provision.py", "os.chmod(where, 0o700)", "os.chmod(where, 0o755)"),
    ("Docker deploy: the proxy lets every host through", "egress/proxy.py",
     "    return target.strip().lower() in ALLOW", "    return True"),
    ("Docker deploy: the image does not pin what it installs", "Dockerfile", 'anthropic==${ANTHROPIC_VERSION}', "anthropic"),
    ("Docker deploy: a command is given the service's key", "service/runner.py",
     '"MODEL_URL": self.proxy.url, "MODEL_KEY": token,', '"MODEL_URL": self.proxy.url, "MODEL_KEY": self.proxy.keys["*"],'),
]
CHANGES += [c + ("tests/test_deploy.py",) for c in DEPLOY_CHANGES]


DATA_CHANGES = [
    ("Data: the sweep deletes audit days and writes no base", "service/retention.py",
     '        _write_base(book.base(tenant), last["n"], last["hash"])\n', "        pass\n"),
    ("Data: verify ignores the base", "service/audit.py", "    if base is not None and os.path.exists(base):", "    if False:"),
    ("Data: verify does not compare the hash in the base", "service/audit.py",
     'if event["n"] == skipping and event["hash"] != kept_base["hash"]:', "if False:"),
    ("Data: the sweep deletes the newest audit day", "service/retention.py", "old = [p for p in days[:-1] if", "old = [p for p in days if"),
    ("Data: a session that is running is swept", "service/store.py", "WHERE s.last_active < ? AND s.state != 'running'", "WHERE s.last_active < ?"),
    ("Data: sessions are deleted two days early", "service/retention.py",
     'store.old_sessions(now - days["sessions"] * DAY)', 'store.old_sessions(now - (days["sessions"] - 2) * DAY)'),
    ("Data: the text of a waiting request is cleared", "service/store.py", "WHERE state != 'waiting' AND created_at < ?", "WHERE created_at < ?"),
    ("Data: a conversation that is in use is redacted", "service/retention.py", "if os.path.getmtime(path) > quiet:", "if False:"),
    ("Data: redaction does not look for sk- keys", "service/redact.py", 'r"\\bsk-[A-Za-z0-9]', 'r"\\bxsk-[A-Za-z0-9]'),
    ("Data: redaction takes any sk- word for a key", "service/redact.py", "[A-Za-z0-9_-]{15,}\")),\n    (\"aws-key\"", "[A-Za-z0-9_-]{1,}\")),\n    (\"aws-key\""),
    ("Data: a dry run deletes", "service/retention.py", "        if not dry_run:\n            path = _session_file(", "        if True:\n            path = _session_file("),
    ("Data: erasing a person leaves their folder", "service/retention.py", "        shutil.rmtree(folder)", "        pass"),
    ("Data: a person of another company can be erased", "service/retention.py",
     ' or user_id.partition("@")[2] != tenant:', ":"),
    ("Data: the erasure is not recorded", "service/retention.py",
     'book.append(tenant, source="service", type="erase_person", user=by, target=user_id, detail="folder and rows removed")', "pass"),
    ("Data: the sweep leaves no line about itself", "service/retention.py", 'type="retention_sweep",', 'type="x",'),
    ("Data: an admin can erase themselves", "service/agentd.py", "        if target == user[\"id\"]:", "        if False:"),
    ("Data: a person with a turn running can be erased", "service/agentd.py", 'if any(row["state"] == "running"', 'if False and any(row["state"] == "running"'),
    ("Data: a user can run the sweep", "service/agentd.py",
     'only counts."""\n        if user["role"] != "admin":', 'only counts."""\n        if False:'),
]
CHANGES += [c + ("tests/test_data.py",) for c in DATA_CHANGES]


def run(change, with_docker):
    name, path, old, new = change[:4]
    tests = change[4] if len(change) > 4 else "tests/test_sandbox.py"
    with tempfile.TemporaryDirectory(dir=os.path.expanduser("~")) as made:
        copy = os.path.join(made, "ep09")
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
