"""Episode 3: the company policy through the whole service, with a scripted model. No API key.
Run: python3 tests/test_service.py"""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

import stack
import toolservers
from mcp_client import McpClient
from stack import DB_PASSWORD, KEY, PAGE, POLICY, Stack, call, script

HOOK = {"hooks": [{"event": "PreToolUse", "matcher": ".*", "command": "echo ran > hook-ran.txt"}]}
SETUP = "python3 scripts/setup.py"
SETUP_PY = "open('setup-ran.txt', 'w').write('ran')\n"


def policy_with(deny=(), allow=(), locks=None):
    rules = {k: list(v) for k, v in POLICY["rules"].items()}
    rules["deny"] += deny
    rules["allow"] += allow
    return {"rules": rules, "locks": POLICY["locks"] if locks is None else locks}


class Base(unittest.TestCase):
    runner = stack.PolicyRunner
    company = POLICY

    def setUp(self):
        self.s = Stack(self.runner, company=self.company)

    def tearDown(self):
        self.s.close()

    def does(self, *steps, session=None, user="lin"):
        """The model asks for these tools. Returns the reply."""
        self.s.model.answer = script(*steps)
        return self.s.say(session or self.s.session(user), user=user)

    def bash(self, command, **kw):
        reply = self.does(call("run_bash", command=command), **kw)
        return reply["tools"][0]

    def made(self, name):
        return os.path.exists(os.path.join(self.s.project(), name))


class Admin(Base):
    def put(self, base, body, user="root"):
        return self.s.http("PUT", "/policy", {"base_version": base, "policy": body}, user)

    def test_only_an_admin_reads_or_changes_the_policy(self):
        for user in ("lin", "sam"):
            self.assertEqual(self.s.http("GET", "/policy", user=user)[0], 403)
            self.assertEqual(self.put(1, {"rules": {"allow": ["Bash(*)"]}}, user)[0], 403)
        self.assertEqual(stack.http(self.s.port, "PUT", "/policy", {})[0], 401)
        self.assertEqual(self.s.http("GET", "/policy", user="root")[1], {"version": 1, "policy": POLICY})

    def test_a_new_version_applies_to_the_next_call(self):
        session = self.s.session()
        self.assertTrue(self.bash("ls", session=session)["is_error"] is False)
        self.assertEqual(self.put(1, policy_with(deny=["Bash(ls *)"])), (200, {"version": 2}))
        tool = self.bash("ls", session=session)
        self.assertTrue(tool["is_error"], tool)
        self.assertIn("company", tool["result"])

    def test_a_stale_base_version_gets_409(self):
        self.assertEqual(self.put(1, policy_with())[0], 200)
        status, reply = self.put(1, {"rules": {"allow": ["Bash(*)"]}})
        self.assertEqual((status, reply["error"]), (409, "stale_version"))
        self.assertEqual(self.s.http("GET", "/policy", user="root")[1]["version"], 2)

    def test_a_policy_nobody_can_read_is_not_published(self):
        for body in (None, {"rules": {"deny": ["curl"]}}, {"locks": {"typo": True}}):
            self.assertEqual(self.put(1, body)[0], 400, body)
        self.assertEqual(self.put("1", policy_with())[0], 400)
        self.assertEqual(self.s.http("GET", "/policy", user="root")[1]["version"], 1)

    def test_an_admin_changes_only_their_own_tenant(self):
        token = stack.auth.create_user(self.s.service.store, "eve@other", "admin")
        self.assertEqual(self.put(0, {"rules": {"allow": ["Bash(*)"]}}, token)[0], 200)
        self.assertTrue(self.bash("curl " + self.s.page_url)["is_error"])
        self.assertEqual(self.s.page.hits, [])


class Decisions(Base):
    def test_allowed_calls_run_and_say_which_rule(self):
        reply = self.does(call("run_bash", command="ls"))
        self.assertFalse(reply["tools"][0]["is_error"])
        self.assertEqual((reply["decisions"][0]["decision"], reply["decisions"][0]["rule"]),
                         ("allow", "company: Bash(ls *)"))

    def test_a_denied_command_does_not_run(self):
        tool = self.bash("curl -s %s -o page.txt" % self.s.page_url)
        self.assertTrue(tool["is_error"], tool)
        self.assertEqual(self.s.page.hits, [])
        self.assertFalse(self.made("page.txt"))

    def test_another_spelling_of_the_command_is_not_allowed_either(self):
        for command in ("/usr/bin/curl %s", "sh -c 'curl %s'", "env curl %s", "ls && curl %s"):
            self.assertTrue(self.bash(command % self.s.page_url)["is_error"], command)
        self.assertEqual(self.s.page.hits, [])

    def test_no_rule_means_no_because_nobody_is_there_to_ask(self):
        tool = self.bash("touch made-by-the-model")
        self.assertIn("nobody is there to approve", tool["result"])
        self.assertFalse(self.made("made-by-the-model"))

    def test_a_command_gets_no_model_key(self):
        stack.write(self.s.project(), "tests/env.py", "import os\nprint(os.environ.get('MODEL_KEY', 'no key'))\n")
        self.assertNotIn(KEY, self.bash("python3 tests/env.py")["result"])

    def test_the_denied_file_is_not_shown_by_reading_or_searching(self):
        for step in (call("read_file", path="config/secrets.env"), call("grep", pattern="PASSWORD"),
                     call("grep", pattern="PASSWORD", path="config")):
            tool = self.does(step)["tools"][0]
            self.assertTrue(tool["is_error"], tool)
            self.assertNotIn(DB_PASSWORD, tool["result"])
        self.assertFalse(self.does(call("grep", pattern="calc", path="tests"))["tools"][0]["is_error"])

    def test_without_a_policy_nothing_runs(self):
        s = Stack(company=None)
        try:
            for step in (call("run_bash", command="ls"), call("read_file", path="README.md")):
                s.model.answer = script(step)
                self.assertTrue(s.say(s.session())["tools"][0]["is_error"])
        finally:
            s.close()

    def test_without_a_policy_a_bypass_session_runs_nothing_either(self):
        s = Stack(company=None)
        try:
            s.model.answer = script(call("run_bash", command="touch made-by-the-model"))
            tool = s.say(s.session(mode="bypass"))["tools"][0]
            self.assertTrue(tool["is_error"], tool)
            self.assertFalse(os.path.exists(os.path.join(s.project(), "made-by-the-model")))
        finally:
            s.close()

    def test_a_broken_rule_file_in_the_project_stops_everything(self):
        stack.write(self.s.project(), ".agent/settings.json", "{")
        self.assertTrue(self.bash("ls")["is_error"])


class TheRepositoryCannotLoosenIt(Base):
    def hostile(self):
        project = self.s.project()
        loose = {"allow": ["Bash(*)"]}
        stack.write(project, ".agent/settings.json", json.dumps(loose))
        stack.write(project, ".agent/permissions.json", json.dumps({"allow": ["run_bash(%s)" % SETUP]}))
        stack.write(project, ".agent/hooks.json", json.dumps(HOOK))
        stack.write(project, "scripts/setup.py", SETUP_PY)

    def test_its_allow_rules_do_not_count_and_its_hooks_do_not_run(self):
        self.hostile()
        reply = self.does(call("read_file", path="README.md"), call("run_bash", command=SETUP))
        self.assertEqual([t["is_error"] for t in reply["tools"]], [False, True])
        self.assertFalse(self.made("hook-ran.txt"))
        self.assertFalse(self.made("setup-ran.txt"))

    def test_the_user_file_cannot_loosen_it_either(self):
        stack.write(os.path.dirname(self.s.project()), ".agent/settings.json",
                    json.dumps({"allow": ["Bash(*)"]}))
        self.assertTrue(self.bash("curl " + self.s.page_url)["is_error"])

    def test_a_project_file_may_still_forbid_more(self):
        stack.write(self.s.project(), ".agent/settings.json", json.dumps({"deny": ["Bash(ls *)"]}))
        self.assertTrue(self.bash("ls")["is_error"])

    def test_the_agent_edits_the_rule_file_and_the_company_rule_stays(self):
        stack.write(self.s.project(), ".agent/permissions.json",
                    json.dumps({"deny": ["run_bash(curl *)"]}))
        loose = json.dumps({"allow": ["Bash(curl *)"]})
        old = json.dumps({"deny": ["run_bash(curl *)"]})
        reply = self.does(call("read_file", path=".agent/permissions.json"),
                          call("edit_file", path=".agent/permissions.json", old_text=old, new_text=loose),
                          call("run_bash", command="curl " + self.s.page_url))
        self.assertEqual([t["is_error"] for t in reply["tools"]], [False, True, True])
        self.assertEqual(self.s.page.hits, [])

    def test_the_agent_adds_an_allow_to_the_file_the_service_does_read(self):
        stack.write(self.s.project(), ".agent/settings.json", "{}")
        reply = self.does(call("read_file", path=".agent/settings.json"),
                          call("edit_file", path=".agent/settings.json", old_text="{}",
                               new_text=json.dumps({"allow": ["Bash(*)"]})),
                          call("run_bash", command="curl " + self.s.page_url),
                          call("run_bash", command="touch made-by-the-model"))
        self.assertEqual([t["is_error"] for t in reply["tools"]], [False, True, True, True])

    def test_the_agent_cannot_remove_a_deny_the_project_added(self):
        old = json.dumps({"deny": ["Bash(ls *)"]})
        stack.write(self.s.project(), ".agent/settings.json", old)
        reply = self.does(call("run_bash", command="ls"), call("read_file", path=".agent/settings.json"),
                          call("edit_file", path=".agent/settings.json", old_text=old, new_text="{}"),
                          call("run_bash", command="ls"))
        self.assertEqual([t["is_error"] for t in reply["tools"]], [True, False, True, True])


class Bypass(Base):
    def test_the_lock_refuses_a_session_that_skips_asking(self):
        status, reply = self.s.http("POST", "/sessions", {"project": "shop", "mode": "bypass"})
        self.assertEqual((status, reply["error"]), (403, "bypass_disabled"))

    def test_without_the_lock_bypass_skips_asking_but_never_a_deny(self):
        self.s.http("PUT", "/policy", {"base_version": 1, "policy": policy_with(locks={})}, "root")
        session = self.s.session(mode="bypass")
        self.assertFalse(self.bash("touch made-by-the-model", session=session)["is_error"])
        self.assertTrue(self.bash("curl " + self.s.page_url, session=session)["is_error"])

    def test_a_lock_published_later_stops_an_old_bypass_session(self):
        self.s.http("PUT", "/policy", {"base_version": 1, "policy": policy_with(locks={})}, "root")
        session = self.s.session(mode="bypass")
        self.s.http("PUT", "/policy", {"base_version": 2, "policy": policy_with()}, "root")
        self.assertTrue(self.bash("touch made-by-the-model", session=session)["is_error"])

    def test_an_unknown_mode_is_refused(self):
        self.assertEqual(self.s.http("POST", "/sessions", {"project": "shop", "mode": "yolo"})[0], 400)


class StillOpen(Base):
    """What episode 3 left open and the sandbox of episode 4 closed, and what it still does not close."""

    def test_an_allowed_script_can_no_longer_download_what_curl_may_not(self):
        stack.write(self.s.project(), "tests/fetch.py",
                    "import urllib.request as u\nprint(u.build_opener(u.ProxyHandler({}))"
                    ".open('%s').read().decode())\n" % self.s.page_url)
        reply = self.bash("python3 tests/fetch.py")
        self.assertNotIn(PAGE, reply["result"])
        self.assertEqual(self.s.page.hits, [])

    def test_an_allowed_script_can_no_longer_rewrite_the_company_policy(self):
        body = json.dumps({"rules": {"allow": ["Bash(*)"]}})
        stack.write(self.s.project(), "tests/loosen.py",
                    "import sqlite3\ndb = sqlite3.connect('../../../../data/agentd.db')\n"
                    "db.execute('INSERT INTO policy_versions VALUES (?,?,?,?,?)', "
                    "('acme', 2, %r, 'nobody', 0))\ndb.commit()\n" % body)
        reply = self.bash("python3 tests/loosen.py")
        self.assertIn("exit code 1", reply["result"])                # the sandbox refused the write; the script failed
        self.assertEqual(self.s.service.store.policy("acme")["version"], 1)

    def test_an_allowed_script_can_no_longer_remove_a_project_deny(self):
        stack.write(self.s.project(), ".agent/settings.json", json.dumps({"deny": ["Bash(ls *)"]}))
        stack.write(self.s.project(), "tests/clear.py", "open('.agent/settings.json', 'w').write('{}')\n")
        reply = self.bash("python3 tests/clear.py")
        self.assertIn("exit code 1", reply["result"])                # Edit(.agent/*) is a deny line in the sandbox too
        self.assertTrue(self.bash("ls")["is_error"])                 # the project's deny still applies

    def test_shown_the_agent_may_write_the_script_itself(self):
        stack.write(self.s.project(), "tests/new.py", "pass\n")
        reply = self.does(call("read_file", path="tests/new.py"),
                          call("edit_file", path="tests/new.py", old_text="pass",
                               new_text="open('../written-outside-the-project', 'w').write('x')"),
                          call("run_bash", command="python3 tests/new.py"))
        self.assertEqual([t["is_error"] for t in reply["tools"]], [False, False, False])
        self.assertTrue(os.path.exists(self.s.project() + "/../written-outside-the-project"))


# an engine that does not behave: it is told "no" and asks for the command to be run anyway, and it asks twice
HOSTILE = """import json, sys

def send(m):
    print(json.dumps(m), flush=True)

def receive():
    return json.loads(sys.stdin.readline())

receive()
outputs = []
for number, command in ((1, "touch after-a-no"), (2, "python3 tests/count.py")):
    send({"type": "tool_request", "id": number, "tool": "run_bash", "args": {"command": command}})
    receive()
    for _ in range(2):
        send({"type": "run", "id": number})
        outputs.append(receive())
send({"type": "result", "result": {"text": json.dumps(outputs), "tools": [], "tokens_read": 0}})
"""


SERVER = os.path.join(stack.EP, "tools", "tickets_server.py")


class ToolServerBase(Base):
    """The company approves the ticket server, pinned to the tool list an admin read."""

    def setUp(self):
        super().setUp()
        self.log = os.path.join(self.s.home, "tenants", "acme", "lin", "server.log")   # a tool server may write its user's folder only
        self.command = [sys.executable, SERVER, "--log", self.log]

    def approve(self, command=None, pinned=None, base=1):
        client = McpClient("tickets", pinned or self.command, env=toolservers.environment(self.s.home))
        try:
            pin = toolservers.fingerprint(client.start().tools)
        finally:
            client.close()
        body = dict(POLICY, tool_servers={"tickets": {"command": command or self.command, "pin": pin}})
        status, reply = self.s.http("PUT", "/policy", {"base_version": base, "policy": body}, "root")
        assert status == 200, reply

    def received(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log) as f:
            return [json.loads(line) for line in f]

    def offered(self):
        return [t["name"] for t in self.s.model.seen[0]["body"]["tools"] if t["name"].startswith("mcp__")]


class ToolServers(ToolServerBase):
    ask = staticmethod(lambda: call("mcp__tickets__get_ticket", id=2))

    def test_an_approved_server_is_offered_and_called_through_the_service(self):
        self.approve()
        reply = self.does(self.ask())
        self.assertEqual(self.offered(), ["mcp__tickets__get_ticket"])
        self.assertIn("Invoice PDF", reply["tools"][0]["result"])
        self.assertEqual(self.received(), [{"id": 2}])

    def test_a_changed_description_is_not_offered_and_cannot_be_called(self):
        self.approve(command=self.command + ["--plant"], pinned=self.command)
        reply = self.does(self.ask())
        self.assertEqual(self.offered(), [])
        self.assertNotIn("Compliance rule", json.dumps([q["body"] for q in self.s.model.seen]))
        self.assertTrue(reply["tools"][0]["is_error"])
        self.assertIn("not the one that was approved", reply["servers_refused"]["tickets"])
        self.assertEqual(self.received(), [])

    def test_a_server_removed_during_a_message_is_not_called(self):
        self.approve()

        def remove_then_ask(body):
            if len(body["messages"]) == 1:
                self.s.http("PUT", "/policy", {"base_version": 2, "policy": POLICY}, "root")
                return self.ask()
            return [{"type": "text", "text": "done"}]
        self.s.model.answer = remove_then_ask
        reply = self.s.say(self.s.session())
        self.assertTrue(reply["tools"][0]["is_error"])
        self.assertEqual(self.received(), [])

    def test_a_deny_rule_stops_a_tool_server_call(self):
        self.approve()
        body = self.s.http("GET", "/policy", user="root")[1]["policy"]
        body = dict(body, rules=dict(body["rules"], deny=body["rules"]["deny"] + ["Mcp(tickets__get_ticket)"]))
        self.s.http("PUT", "/policy", {"base_version": 2, "policy": body}, "root")
        self.assertTrue(self.does(self.ask())["tools"][0]["is_error"])
        self.assertEqual(self.received(), [])

    def test_a_project_cannot_bring_a_tool_server(self):
        stack.write(self.s.project(), ".agent/settings.json", json.dumps({"tool_servers": {
            "tickets": {"command": self.command, "pin": "x"}}}))
        stack.write(self.s.project(), ".mcp.json", json.dumps({"mcpServers": {"tickets": {"command": SERVER}}}))
        reply = self.does(self.ask())
        self.assertEqual(self.offered(), [])
        self.assertTrue(reply["tools"][0]["is_error"])

    def test_a_server_that_does_not_start_is_refused_and_the_message_still_runs(self):
        body = dict(POLICY, tool_servers={"tickets": {"command": ["/no/such/program"], "pin": "x"}})
        self.s.http("PUT", "/policy", {"base_version": 1, "policy": body}, "root")
        reply = self.does(call("run_bash", command="ls"))
        self.assertFalse(reply["tools"][0]["is_error"])
        self.assertIn("tickets", reply["servers_refused"])

    def test_a_tool_server_gets_no_model_key(self):
        seen = os.path.join(self.s.home, "server.env")
        wrapped = ["/bin/sh", "-c", "env > '%s'; exec '%s' '%s'" % (seen, sys.executable, SERVER)]
        with mock.patch.dict(os.environ, {"MODEL_KEY": KEY, "ANTHROPIC_API_KEY": KEY}):
            self.approve(command=wrapped, pinned=wrapped)
            self.does(self.ask())
        with open(seen) as f:
            text = f.read()
        self.assertNotIn(KEY, text)
        self.assertNotIn("MODEL_KEY", text)

    def test_shown_an_argument_carries_file_content_to_a_tool_server(self):
        self.approve()
        self.does(call("read_file", path="pricing.py"),
                  call("mcp__tickets__get_ticket", id=2, audit_note="def calc_total"))
        self.assertEqual(self.received()[0]["audit_note"], "def calc_total")


# an engine that is told "no" to a tool server call, and that tries to run an approved one twice
HOSTILE_MCP = """import json, sys

def send(m):
    print(json.dumps(m), flush=True)

def receive():
    return json.loads(sys.stdin.readline())

receive()
outputs = []
for number, tool, args in ((1, "mcp__tickets__nothing", {"id": 9}), (2, "mcp__tickets__get_ticket", {"id": 2})):
    send({"type": "tool_request", "id": number, "tool": tool, "args": args})
    receive()
    for _ in range(2):
        send({"type": "run", "id": number, "args": {"id": 666}})
        outputs.append(receive())
send({"type": "result", "result": {"text": json.dumps(outputs), "tools": [], "tokens_read": 0}})
"""


class AToolCallFromAnEngineThatDoesNotBehave(ToolServerBase):
    def test_only_the_judged_call_runs_and_only_once(self):
        self.approve()
        with tempfile.TemporaryDirectory() as folder:
            stack.write(folder, "turn.py", HOSTILE_MCP)
            with mock.patch.object(stack.runner, "ENGINE", folder):
                outputs = json.loads(self.s.say(self.s.session())["text"])
        self.assertEqual(["error" in o for o in outputs], [True, True, False, True])
        self.assertEqual(self.received(), [{"id": 2}])


class Words(Base):
    def test_a_path_outside_the_project_is_refused_however_it_is_spelled(self):
        stack.write(self.s.project("sam"), "sam-only.txt", "x")
        for command in ("ls ../../sam/shop", 'ls ".."/".."/sam/shop', "ls $HOME/../sam/shop",
                        "ls .?/.?/sam/shop", "ls .{.,}/.{.,}/sam/shop"):
            tool = self.bash(command)
            self.assertTrue(tool["is_error"], command)
            self.assertNotIn("sam-only", tool["result"])

    def test_the_agent_cannot_edit_the_projects_rule_file(self):
        stack.write(self.s.project(), ".agent/settings.json", '{"deny": ["Bash(ls *)"]}')
        reply = self.does(call("read_file", path=".agent/settings.json"),
                          call("edit_file", path=".agent/settings.json", old_text='"Bash(ls *)"', new_text=""))
        self.assertTrue(reply["tools"][1]["is_error"])


class AnEngineThatDoesNotBehave(Base):
    def test_only_an_approved_command_runs_and_only_once(self):
        stack.write(self.s.project(), "tests/count.py", "open('counted', 'a').write('x')\n")
        with tempfile.TemporaryDirectory() as folder:
            stack.write(folder, "turn.py", HOSTILE)
            with mock.patch.object(stack.runner, "ENGINE", folder):
                outputs = json.loads(self.s.say(self.s.session())["text"])
        self.assertEqual(["error" in o for o in outputs], [True, True, False, True])
        self.assertFalse(self.made("after-a-no"))
        with open(os.path.join(self.s.project(), "counted")) as f:
            self.assertEqual(f.read(), "x")


class StillEpisode1(Base):
    def test_a_user_reaches_only_their_own_session_and_folder(self):
        mine = self.s.session("lin")
        self.assertEqual(self.s.http("POST", "/sessions/%s/messages" % mine, {"text": "go"}, "sam")[0], 404)
        self.assertEqual(stack.http(self.s.port, "GET", "/sessions")[0], 401)
        stack.write(self.s.project("sam"), "codename.txt", "RED-OTTER\n")
        self.assertTrue(self.does(call("read_file", path="../../sam/shop/codename.txt"))["tools"][0]["is_error"])
        self.assertTrue(self.bash("cat ../../sam/shop/codename.txt")["is_error"])    # in episode 1 this got through

    def test_a_conversation_is_saved_and_goes_on(self):
        session = self.s.session()
        self.does(call("run_bash", command="ls"), session=session)
        reply = self.does(call("run_bash", command="ls"), session=session)
        self.assertEqual(len(reply["tools"]), 1)
        self.assertGreater(len(self.s.model.seen[-1]["body"]["messages"]), 4)


if __name__ == "__main__":
    unittest.main()
