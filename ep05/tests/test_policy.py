"""Episode 3: decide(), one function: may this call run. No API key. Run: python3 tests/test_policy.py"""
import json
import os
import tempfile
import unittest

import stack  # noqa: F401  (puts the service folder on the path)
import policy


def rules(source="company", **lists):
    return policy.parse_rules(lists, source)


class Decide(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.realpath(self.tmp.name) + "/shop"
        os.makedirs(self.root + "/docs")
        for name in ("cart.py", "secret.txt", "docs/a.md"):
            open(os.path.join(self.root, name), "w").close()

    def tearDown(self):
        self.tmp.cleanup()

    def effect(self, tool, args, company, others=(), locks=None):
        return policy.decide(company, list(others), locks or {}, tool, args, self.root).effect

    def bash(self, command, company, **kw):
        return self.effect("run_bash", {"command": command}, company, **kw)

    def read(self, path, company, tool="read_file", **kw):
        return self.effect(tool, {"path": path, "pattern": "."}, company, **kw)

    def test_deny_then_ask_then_allow_and_no_rule_asks(self):
        r = rules(deny=["Bash(rm *)"], ask=["Bash(git push *)"], allow=["Bash(*)"])
        self.assertEqual(self.bash("rm -r build", r), "deny")
        self.assertEqual(self.bash("git push origin", r), "ask")
        self.assertEqual(self.bash("ls", r), "allow")
        self.assertEqual(self.bash("ls", rules()), "ask")

    def test_a_company_deny_beats_a_user_allow(self):
        mine = rules("user", allow=["Bash(curl *)"])
        self.assertEqual(self.bash("curl x", rules(deny=["Bash(curl *)"]), others=mine), "deny")

    def test_the_lock_drops_other_allow_rules_but_keeps_their_deny(self):
        mine = rules("user", allow=["Bash(make *)"], deny=["Bash(ls *)"])
        locked = {"company_rules_only": True}
        self.assertEqual(self.bash("make all", rules(), others=mine), "allow")
        self.assertEqual(self.bash("make all", rules(), others=mine, locks=locked), "ask")
        self.assertEqual(self.bash("ls -l", rules(allow=["Bash(ls *)"]), others=mine, locks=locked), "deny")

    def test_every_part_of_a_command_is_judged(self):
        r = rules(deny=["Bash(curl *)"], allow=["Bash(ls *)"])
        for command in ("ls && curl x", "ls; curl x", "ls | curl x", "ls\ncurl x", "ls & curl x", "CURL x"):
            self.assertEqual(self.bash(command, r), "deny", command)
        self.assertEqual(self.bash("ls && make", r), "ask")

    def test_a_command_that_writes_or_builds_commands_is_never_allowed_by_itself(self):
        r = rules(allow=["Bash(ls *)", "Bash(echo *)"])
        for command in ("echo x > cart.py", "ls $(make)", "echo `make`", "ls <(make)"):
            self.assertEqual(self.bash(command, r), "ask", command)

    def test_read_rules_cover_read_file_and_grep(self):
        r = rules(deny=["Read(secret.txt)"], allow=["Read(*)"])
        self.assertEqual(self.read("cart.py", r), "allow")
        self.assertEqual(self.read("secret.txt", r), "deny")
        self.assertEqual(self.read("secret.txt", r, tool="grep"), "deny")
        self.assertEqual(self.read(".", r, tool="grep"), "deny")          # the folder holds the denied file
        self.assertEqual(self.effect("grep", {"pattern": "x"}, r), "deny")  # no path means the whole project
        self.assertEqual(self.read("docs", r, tool="grep"), "allow")

    def test_a_denied_file_cannot_be_reached_by_another_spelling(self):
        r = rules(deny=["Read(secret.txt)"], allow=["Read(*)"])
        os.symlink(self.root + "/secret.txt", self.root + "/docs/alias")
        for path in ("./secret.txt", "docs/../secret.txt", self.root + "/secret.txt", "SECRET.TXT", "docs/alias"):
            self.assertEqual(self.read(path, r), "deny", path)
        self.assertEqual(self.read("docs", r, tool="grep"), "deny")       # the link inside the folder

    def test_outside_the_project_is_denied_whatever_the_rules_say(self):
        r = rules(allow=["Read(*)", "Edit(*)"])
        os.symlink("/etc/hosts", self.root + "/out")
        for path in ("../x", "/etc/hosts", "out", "a\0b"):
            self.assertEqual(self.read(path, r), "deny", repr(path))
        self.assertEqual(self.effect("edit_file", {"path": "../x"}, r), "deny")
        self.assertEqual(self.read(".", r, tool="grep"), "deny")          # it holds the link that leads outside

    def test_an_unknown_tool_is_denied(self):
        everything = rules(allow=["Read(*)", "Edit(*)", "Bash(*)"])
        for tool in ("send_message", "delegate", "write_file", "Bash"):
            self.assertEqual(self.effect(tool, {}, everything), "deny", tool)

    def test_a_rule_the_policy_does_not_understand_is_an_error(self):
        for text in ("Write(*)", "run_bash(ls)", "bash(ls)", "Bash", "Bash()", 7):
            with self.assertRaises(policy.PolicyError, msg=repr(text)):
                rules(deny=[text])


    def test_a_command_the_shell_would_rewrite_is_not_covered_by_an_allow_rule(self):
        r = rules(allow=["Bash(ls *)", "Bash(ls)", "Bash(python3 tests/*)"])
        os.symlink("/etc", self.root + "/out")
        tricks = ('ls ".."/x', "ls '..'/x", "ls \\.\\./x", "ls $HOME", "ls ${HOME}", "ls .?/x", "ls .*", "ls .[.]/x",
                  "ls .{.,}/x", "ls ~", "ls /etc", "ls -f/etc/hosts", "ls --file=/etc", "ls ../x", "ls out",
                  "python3 tests/../cart.py", "ls\t..")
        for command in tricks:
            self.assertEqual(self.bash(command, r, locks={"plain_commands_only": True}), "ask", repr(command))
        for command in ("ls", "ls -la docs", "ls docs/a.md && ls cart.py", "python3 tests/test_x.py -k=total",
                        "ls -la " + self.root, "ls %s/docs" % self.root):      # models name their own folder in full
            self.assertEqual(self.bash(command, r, locks={"plain_commands_only": True}), "allow", command)

    def test_without_the_lock_those_words_are_allowed_as_in_episode_2(self):
        r = rules(allow=["Bash(ls *)", "Bash(python3 tests/*)"])
        for command in ('ls ".."/x', "ls $HOME", "ls .?/x", "ls /etc", "python3 tests/../cart.py"):
            self.assertEqual(self.bash(command, r), "allow", command)

    def test_a_deny_still_wins_over_a_command_that_is_not_plain(self):
        r = rules(deny=["Bash(curl *)"], allow=["Bash(*)"])
        self.assertEqual(self.bash('curl "x"', r, locks={"plain_commands_only": True}), "deny")

    def test_tool_server_calls_need_an_mcp_rule(self):
        r = rules(deny=["Mcp(tickets__delete_ticket)"], allow=["Mcp(tickets__*)"])
        self.assertEqual(self.effect("mcp__tickets__get_ticket", {"id": 1}, r), "allow")
        self.assertEqual(self.effect("mcp__tickets__delete_ticket", {"id": 1}, r), "deny")
        self.assertEqual(self.effect("mcp__other__get_ticket", {}, r), "ask")
        self.assertEqual(self.effect("mcp__tickets__get_ticket", {}, rules(allow=["Read(*)", "Bash(*)"])), "ask")

    def test_only_a_well_formed_tool_server_is_accepted(self):
        good = {"command": ["python3", "s.py"], "pin": "abc"}
        self.assertEqual(policy.tool_servers({"tool_servers": {"tickets": good}}), {"tickets": good})
        for bad in ([], {"T": good}, {"a__b": good}, {"t": {"command": "python3", "pin": "a"}},
                    {"t": {"command": [], "pin": "a"}}, {"t": {"command": ["x"]}},
                    {"t": dict(good, env={})}):
            with self.assertRaises(policy.PolicyError, msg=repr(bad)):
                policy.parse_company({"tool_servers": bad})


class CompanyPolicy(unittest.TestCase):
    def test_the_example_policy_can_be_read(self):
        company, locks = policy.parse_company(stack.POLICY)
        self.assertTrue(company)
        self.assertEqual(locks, {"company_rules_only": True, "disable_bypass": True, "plain_commands_only": True})

    def test_anything_unknown_in_a_policy_is_an_error(self):
        for body in (None, [], {"rule": {}}, {"rules": {"denny": []}}, {"rules": []}, {"locks": {"disable_bypas": True}},
                     {"locks": {"disable_bypass": "false"}}, {"rules": {"deny": ["Write(*)"]}}):
            with self.assertRaises(policy.PolicyError, msg=repr(body)):
                policy.parse_company(body)


class RuleFiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = os.path.realpath(self.tmp.name)
        os.makedirs(self.base + "/.agent")
        self.path = self.base + "/.agent/settings.json"

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, body):
        with open(self.path, "w") as f:
            f.write(body if isinstance(body, str) else json.dumps(body))

    def load(self):
        return policy.file_rules(self.path, self.base, "project")

    def test_only_deny_and_ask_count(self):
        self.write({"allow": ["Bash(*)"], "ask": ["Bash(make *)"], "deny": ["Bash(rm *)"]})
        self.assertEqual(sorted(r.effect for r in self.load()), ["ask", "deny"])

    def test_no_file_is_no_rules(self):
        self.assertEqual(self.load(), [])

    def test_a_broken_file_is_an_error_that_does_not_quote_it(self):
        self.write("SECRET-CONTENT {")
        with self.assertRaises(policy.PolicyError) as caught:
            self.load()
        self.assertNotIn("SECRET", str(caught.exception))

    def test_a_link_to_somewhere_else_is_not_followed(self):
        os.symlink("/etc/hosts", self.path)
        with self.assertRaises(policy.PolicyError):
            self.load()


if __name__ == "__main__":
    unittest.main()
