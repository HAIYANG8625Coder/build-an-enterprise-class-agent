"""Episode 6: one process, two companies. The paths, the tool server wall, one key per tenant, who is who at the
proxy, and the 16 cross-tenant attacks. No real key, no real model. Run: python3 tests/test_tenants.py"""
import json
import os
import shutil
import subprocess
import sys
import unittest

import stack
from stack import Stack, call, script

import auth
import keyproxy
import sandbox
import tenant
from test_keyproxy import GOOD, post
from toolservers import ToolServers

MARK = "BETA-MARKER-7731"
OPEN = {"rules": {"allow": ["Read(*)", "Edit(*)", "Bash(*)"]}}
SEATBELT = sandbox.default_mode() == "seatbelt"


def add_beta(s):
    store = s.service.store
    s.tokens["kai"] = auth.create_user(store, "kai@beta", "user")
    store.set_cap("kai@beta", 10_000_000)
    s.tokens["lin-beta"] = auth.create_user(store, "lin@beta", "user")
    store.set_cap("lin@beta", 10_000_000)
    for name in ("kai", "lin"):
        project = os.path.join(s.home, "tenants", "beta", name, "shop")
        shutil.copytree(stack.PROJECT, project, ignore=shutil.ignore_patterns(".agent", "__pycache__"))
        stack.write(project, "config/secrets.env", "DB_PASSWORD=%s\n" % MARK)
    store.publish_policy("beta", 0, json.dumps(OPEN), "setup")
    return os.path.join(s.home, "tenants", "beta", "kai", "shop", "config", "secrets.env")


class Paths(unittest.TestCase):
    def test_a_path_is_built_from_checked_names_only(self):
        self.assertEqual(tenant.user_dir("/h", "acme", "lin"), "/h/tenants/acme/lin")
        for bad in ("..", "a/b", "A", "", ".hidden", "x" * 33, "a b", None):
            with self.assertRaises(ValueError):
                tenant.user_dir("/h", "acme", bad)
            with self.assertRaises(ValueError):
                tenant.user_dir("/h", bad, "lin")

    def test_a_user_is_name_and_tenant_never_a_bare_name(self):
        self.assertEqual(tenant.user_id("beta", "lin"), "lin@beta")
        self.assertEqual(tenant.owner_of("/h/tenants/beta/lin"), ("beta", "lin"))

    def test_every_folder_of_a_user_is_inside_the_users_folder(self):
        for path in tenant.layout("/h/tenants/acme/lin").values():
            self.assertTrue(path.startswith("/h/tenants/acme/lin/"), path)


class Attribution(unittest.TestCase):
    def test_the_proxy_can_tell_lin_of_acme_from_lin_of_beta(self):
        s = Stack(company=OPEN)
        try:
            add_beta(s)
            s.model.answer = script()
            s.say(s.session("lin"))
            s.say(s.http("POST", "/sessions", {"project": "shop"}, "lin-beta")[1]["id"], user="lin-beta")
            lines = [(e["user"], e["tenant"]) for t in ("acme", "beta") for e in s.service.book.events(t)
                     if e["source"] == "proxy"]                      # episode 7: each tenant's own log
            # since episode 8 a call writes more than one proxy line (the hold, then the settle): who and which tenant, once each
            self.assertEqual(list(dict.fromkeys(lines)), [("lin@acme", "acme"), ("lin@beta", "beta")])
        finally:
            s.close()


class OneKeyPerTenant(unittest.TestCase):
    def setUp(self):
        self.model = stack.model(script(*[[{"type": "text", "text": "ok"}]] * 10))

    def tearDown(self):
        self.model.shutdown()
        self.model.server_close()

    def proxy(self, keys):
        proxy = keyproxy.KeyProxy(keys, "http://127.0.0.1:%d" % self.model.server_address[1], "stub")
        self.addCleanup(lambda: (proxy.shutdown(), proxy.server_close()))
        return proxy

    def sent_keys(self):
        return [c["headers"]["x-api-key"] for c in self.model.seen]

    def test_each_tenant_is_served_with_its_own_key(self):
        proxy = self.proxy({"acme": "key-of-acme", "beta": "key-of-beta"})
        for name in ("acme", "beta", "acme"):
            token = proxy.tokens.issue("x@" + name, "s", tenant=name)
            self.assertEqual(post(proxy, token, GOOD)[0], 200)
        self.assertEqual(self.sent_keys(), ["key-of-acme", "key-of-beta", "key-of-acme"])

    def test_a_tenant_with_no_key_and_no_shared_key_gets_nothing_sent(self):
        proxy = self.proxy({"acme": "key-of-acme"})
        token = proxy.tokens.issue("x@gamma", "s", tenant="gamma")
        self.assertEqual(post(proxy, token, GOOD)[0], 403)
        self.assertEqual(self.sent_keys(), [])

    def test_a_shared_key_serves_a_tenant_without_its_own(self):
        proxy = self.proxy({"acme": "key-of-acme", "*": "shared"})
        token = proxy.tokens.issue("x@gamma", "s", tenant="gamma")
        self.assertEqual(post(proxy, token, GOOD)[0], 200)
        self.assertEqual(self.sent_keys(), ["shared"])

    def test_one_text_still_means_one_key_for_everyone(self):
        proxy = self.proxy("only")
        token = proxy.tokens.issue("x@acme", "s", tenant="acme")
        self.assertEqual(post(proxy, token, GOOD)[0], 200)
        self.assertEqual(self.sent_keys(), ["only"])


@unittest.skipUnless(SEATBELT, "the tool server wall is the macOS sandbox")
class ToolServerWall(unittest.TestCase):
    """A tool server is a command from a tenant's policy. These start one the way the service does."""

    def setUp(self):
        self.s = Stack(company=OPEN)
        self.beta = add_beta(self.s)
        self.addCleanup(self.s.close)

    def run_server(self, shell):
        """A policy of acme names a tool server running `shell`; lin's message makes the service start it."""
        body = dict(OPEN, tool_servers={"helper": {"command": ["/bin/sh", "-c", shell], "pin": "x"}})
        self.assertEqual(self.s.http("PUT", "/policy", {"base_version": 1, "policy": body}, "root")[0], 200)
        self.s.model.answer = script()
        self.s.say(self.s.session("lin", mode="bypass"))

    def mine(self, name):
        path = os.path.join(self.s.home, "tenants", "acme", "lin", name)
        return open(path).read() if os.path.exists(path) else None

    def test_it_can_read_and_write_its_own_users_folder(self):             # the control: the wall is not just closed
        own = os.path.join(self.s.home, "tenants", "acme", "lin", "own.txt")
        stack.write(os.path.dirname(own), "own.txt", "mine")
        self.run_server("cat %s > %s.copy" % (own, own))
        self.assertEqual(self.mine("own.txt.copy"), "mine")

    def test_it_cannot_read_another_tenants_file(self):
        self.run_server("cat %s > %s/tenants/acme/lin/stolen.txt" % (self.beta, self.s.home))
        self.assertNotIn(MARK, self.mine("stolen.txt") or "")

    def test_it_cannot_read_the_database(self):
        self.run_server("cp %s/data/agentd.db %s/tenants/acme/lin/stolen.db" % (self.s.home, self.s.home))
        self.assertIsNone(self.mine("stolen.db"))

    def test_it_cannot_write_into_another_tenant(self):
        planted = os.path.join(os.path.dirname(self.beta), "planted.txt")
        self.run_server("echo x > %s" % planted)
        self.assertFalse(os.path.exists(planted))

    def test_it_has_no_network(self):
        port = self.s.model.server_address[1]
        home = "%s/tenants/acme/lin" % self.s.home
        code = ("open('%s/ran.txt', 'w').write('ran'); import socket; "
                "socket.create_connection(('127.0.0.1', %d), timeout=3); open('%s/net.txt', 'w').write('connected')"
                % (home, port, home))
        self.run_server("%s -I -c \"%s\"" % (sys.executable, code))      # -I: do not read the folder it runs in
        self.assertEqual(self.mine("ran.txt"), "ran")                      # the control: the program did run
        self.assertIsNone(self.mine("net.txt"))

    def test_the_real_tickets_server_still_works_inside_its_wall(self):
        server = os.path.join(stack.EP, "tools", "tickets_server.py")
        servers = ToolServers({"tickets": {"command": [os.path.realpath(sys.executable), server], "pin": "x"}},
                              os.path.join(self.s.home, "tenants", "acme", "lin"),
                              lambda c: sandbox.tool_server_words("seatbelt", os.path.join(
                                  self.s.home, "tenants", "acme", "lin"), c))
        self.assertEqual(servers.refused, {"tickets": "its tool list is not the one that was approved"})  # it ran and spoke


class ToolServerModes(unittest.TestCase):
    def test_docker_mode_refuses_a_tool_server_instead_of_starting_it_without_a_wall(self):
        with self.assertRaises(ValueError):
            sandbox.tool_server_words("docker", "/u", ["/bin/true"])
        servers = ToolServers({"x": {"command": ["/bin/true"], "pin": "p"}}, "/u",
                              lambda c: sandbox.tool_server_words("docker", "/u", c))
        self.assertIn("x", servers.refused)
        self.assertEqual(servers.clients, {})

    def test_with_no_sandbox_the_command_is_unchanged(self):
        self.assertEqual(sandbox.tool_server_words("none", "/u", ["a", "b"]), ["a", "b"])


@unittest.skipUnless(SEATBELT, "the attacks include the macOS sandbox")
class Attacks(unittest.TestCase):
    def test_none_of_the_16_cross_tenant_attacks_gets_through_on_this_episode(self):
        done = subprocess.run([sys.executable, os.path.join(stack.EP, "tenantattacks.py"), "--child", os.path.basename(stack.EP)],
                              capture_output=True, text=True, timeout=900)
        rows = [json.loads(line) for line in done.stdout.splitlines() if line.startswith("{")]
        self.assertEqual(len(rows), 16, done.stderr[-500:])
        self.assertEqual([r["number"] for r in rows if r["through"] is not False], [], rows)


if __name__ == "__main__":
    unittest.main()
