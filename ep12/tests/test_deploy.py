"""Episode 12: the deployed system. The Dockerfile and compose.yaml are read as data, and the stack is really started (three
containers, dummy key, a free port) and attacked from the inside, as the engine's own Linux user. No model, no real key.
Needs Docker (Colima on the Mac, the daemon on Linux). SKIP_DOCKER=1 runs only the first class.
Run: python3 tests/test_deploy.py"""
import json
import os
import random
import shutil
import socket
import subprocess
import sys
import time
import unittest
import urllib.request

EP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(EP, "service"))
import sandbox  # noqa: E402

DOCKER = shutil.which("docker")
SKIP = bool(os.environ.get("SKIP_DOCKER")) or not DOCKER
DUMMY_KEY = "dummy-key-for-the-deploy-test"
CAPS = 0xCB          # SETUID 7, SETGID 6, FOWNER 3, DAC_OVERRIDE 1, CHOWN 0 (the service container, and nothing else)


class RunAs(unittest.TestCase):
    """The rule that picks the Linux user of a child. Needs no Docker."""

    def setUp(self):
        self.folder = os.path.join(os.path.realpath(os.environ.get("TMPDIR", "/tmp")), "deploytest-%d" % os.getpid())
        os.makedirs(self.folder, exist_ok=True)
        self.addCleanup(shutil.rmtree, self.folder, True)
        self.old = os.environ.get("AGENTD_RUN_AS")
        self.addCleanup(lambda: os.environ.pop("AGENTD_RUN_AS", None) if self.old is None else os.environ.update(AGENTD_RUN_AS=self.old))

    def test_off_on_the_mac(self):
        os.environ.pop("AGENTD_RUN_AS", None)
        self.assertEqual(sandbox.run_as(self.folder), {})
        self.assertIsNone(sandbox.tenant_uid(self.folder))

    def test_the_child_is_the_owner_of_the_persons_folder(self):
        os.environ["AGENTD_RUN_AS"] = str(os.getuid() - 1)
        got = sandbox.run_as(self.folder)
        self.assertEqual((got["user"], got["group"], got["extra_groups"]), (os.getuid(), os.getuid(), []))
        self.assertEqual(got["umask"], 0o077)

    def test_a_folder_owned_by_the_service_is_refused(self):
        os.environ["AGENTD_RUN_AS"] = str(os.getuid())        # the folder's owner is at or below the base: that is the service
        with self.assertRaises(PermissionError):
            sandbox.run_as(self.folder)

    def test_root_is_never_chosen(self):
        os.environ["AGENTD_RUN_AS"] = "20000"
        with unittest.mock.patch("os.stat", return_value=os.stat_result((0o40700, 1, 1, 1, 0, 0, 0, 0, 0, 0))):
            with self.assertRaises(PermissionError):
                sandbox.run_as(self.folder)


import unittest.mock  # noqa: E402


def compose(project, *args, env=None, check=True, stdin=None, timeout=300):
    e = dict(os.environ, MODEL_KEY=DUMMY_KEY, **(env or {}))
    done = subprocess.run([DOCKER, "compose", "-p", project, *args], cwd=EP, env=e, input=stdin, capture_output=True,
                          text=True, timeout=timeout)
    if check and done.returncode:
        raise AssertionError("docker compose %s failed:\n%s" % (" ".join(args), done.stderr[-800:]))
    return done


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for_service(port, seconds=60):
    """True when /health answers 200. A connection that is accepted and dropped (the front door is up, the service is not)
    counts as not yet."""
    end = time.time() + seconds
    while time.time() < end:
        try:
            if get(port, "/health") == 200:
                return True
        except OSError:
            pass
        time.sleep(0.5)
    return False


def get(port, path, token=None):
    request = urllib.request.Request("http://127.0.0.1:%d%s" % (port, path),
                                     headers={"authorization": "Bearer " + token} if token else {})
    try:
        with urllib.request.urlopen(request, timeout=10) as f:
            return f.status
    except urllib.error.HTTPError as e:
        return e.code


@unittest.skipIf(SKIP, "no Docker")
class Config(unittest.TestCase):
    """compose.yaml, as Docker reads it."""

    @classmethod
    def setUpClass(cls):
        cls.c = json.loads(compose("agentd-config", "config", "--format", "json").stdout)

    def test_the_service_network_has_no_way_out(self):
        self.assertTrue(self.c["networks"]["inner"]["internal"])
        self.assertEqual(list(self.c["services"]["agentd"]["networks"]), ["inner"])

    def test_only_the_front_door_and_the_proxy_touch_the_outside(self):
        out = [n for n, s in self.c["services"].items() if "outer" in s.get("networks", {})]
        self.assertEqual(sorted(out), ["egress", "gate"])

    def test_only_the_front_door_publishes_a_port_and_only_on_loopback(self):
        published = {n: s["ports"] for n, s in self.c["services"].items() if s.get("ports")}
        self.assertEqual(list(published), ["gate"])
        self.assertEqual(published["gate"][0]["host_ip"], "127.0.0.1")

    def test_every_container_is_locked_down(self):
        for name, s in self.c["services"].items():
            self.assertTrue(s["read_only"], name)
            self.assertEqual(s["cap_drop"], ["ALL"], name)
            self.assertIn("no-new-privileges:true", s["security_opt"], name)
            self.assertTrue(s["pids_limit"], name)

    def test_only_the_service_has_capabilities_and_only_five(self):
        self.assertEqual(sorted(self.c["services"]["agentd"]["cap_add"]), ["CHOWN", "DAC_OVERRIDE", "FOWNER", "SETGID", "SETUID"])
        for name in ("egress", "gate"):
            self.assertNotIn("cap_add", self.c["services"][name])
            self.assertNotIn(self.c["services"][name].get("user", "0"), ("0", "0:0", "root"), name)

    def test_the_key_is_not_in_the_file_and_the_model_is_named(self):
        with open(os.path.join(EP, "compose.yaml")) as f:
            text = f.read()
        self.assertNotIn("sk-", text)
        env = self.c["services"]["agentd"]["environment"]
        self.assertEqual(env["MODEL_NAME"], "deepseek-flash")
        self.assertEqual(env["AGENTD_RUN_AS"], "20000")

    def test_the_image_pins_what_it_installs(self):
        with open(os.path.join(EP, "Dockerfile")) as f:
            text = f.read()
        self.assertRegex(text, r'anthropic==\$\{ANTHROPIC_VERSION\}')
        self.assertRegex(text, r"ARG ANTHROPIC_VERSION=\d+\.\d+\.\d+")


@unittest.skipIf(SKIP, "no Docker")
class Running(unittest.TestCase):
    """The stack up, and attacked from inside."""

    @classmethod
    def setUpClass(cls):
        cls.project = "agentd-t%d" % random.randrange(10 ** 6)
        cls.port = free_port()
        cls.env = {"AGENTD_PUBLISH": str(cls.port)}
        compose(cls.project, "up", "-d", "--build", env=cls.env, timeout=900)
        cls.tokens = {}
        for args in (["acme", "root:admin", "lin:user"], ["zed", "ann:user"]):
            out = compose(cls.project, "exec", "-T", "agentd", "python3", "service/provision.py", *args, env=cls.env).stdout
            for line in out.splitlines():
                cls.tokens[line.split("@")[0]] = line.split("token: ")[1].strip()
        assert wait_for_service(cls.port), "the service did not come up"

    @classmethod
    def tearDownClass(cls):
        compose(cls.project, "down", "-v", env=cls.env, check=False)

    def x(self, *args, stdin=None):
        return compose(self.project, "exec", "-T", *args, env=self.env, stdin=stdin, check=False)

    def run_command(self, command, who="lin", tenant="acme"):
        """One command through the service's own runner, as the engine would start it: the person's Linux user, no key."""
        script = ("import sys, json\nsys.path.insert(0, '/app/service')\nimport runner, store\nhome = '/var/lib/agentd'\n"
                  "r = runner.PolicyRunner('m', 'http://127.0.0.1:1', 'k', store=store.Store(home + '/data/agentd.db'), sandbox_mode='none')\n"
                  "d = home + '/tenants/%(t)s/%(w)s'\njob = {'tenant': '%(t)s', 'user_dir': d, 'project': d + '/shop', 'mode': 'ask', "
                  "'user': '%(w)s@%(t)s', 'session': 'x'}\nprint(json.dumps(r.command(job, sys.stdin.read())[1]))\n") % {"t": tenant, "w": who}
        done = compose(self.project, "exec", "-T", "agentd", "python3", "-c", script, env=self.env, stdin=command, check=False)
        self.assertEqual(done.returncode, 0, done.stderr[-400:])
        return json.loads(done.stdout.strip().splitlines()[-1])

    # the front door and the service
    def test_the_service_answers_through_the_front_door(self):
        self.assertEqual(get(self.port, "/health"), 200)

    def test_the_front_door_does_not_replace_the_login(self):
        self.assertEqual(get(self.port, "/sessions"), 401)
        self.assertEqual(get(self.port, "/sessions", self.tokens["lin"]), 200)

    # what the engine's user can and cannot do
    def test_a_command_runs_as_its_own_user_with_no_capabilities(self):
        out = self.run_command("id -u; grep CapEff /proc/self/status")
        uid = int(out.splitlines()[0])
        self.assertGreater(uid, 20000)
        self.assertIn("0000000000000000", out)

    def test_a_command_cannot_read_the_services_secrets(self):
        out = self.run_command("cat /proc/1/environ; cat /var/lib/agentd/data/agentd.db; ls /var/lib/agentd/audit /var/lib/agentd/anchors")
        self.assertEqual(out.count("Permission denied"), 4, out)
        self.assertNotIn(DUMMY_KEY, out)

    def test_a_command_has_no_key_in_its_own_environment(self):
        self.assertNotIn(DUMMY_KEY, self.run_command("env"))

    def test_the_engine_is_given_a_session_token_and_never_the_key(self):
        """`docker exec` shows the container's environment, not the engine's, so ask the runner what it builds."""
        script = ("import sys, json\nsys.path.insert(0, '/app/service')\nimport runner, store\nhome = '/var/lib/agentd'\n"
                  "r = runner.PolicyRunner('m', 'http://127.0.0.1:1', 'REALKEY-" + DUMMY_KEY + "', store=store.Store(home + '/data/agentd.db'), sandbox_mode='none')\n"
                  "print(json.dumps(r.environment(home + '/tenants/acme/lin', 'SESSIONTOKEN')))")
        env = json.loads(self.x("agentd", "python3", "-c", script).stdout.strip().splitlines()[-1])
        self.assertEqual(env["MODEL_KEY"], "SESSIONTOKEN")
        self.assertNotIn(DUMMY_KEY, json.dumps(env))
        self.assertTrue(env["MODEL_URL"].startswith("http://127.0.0.1:"))

    def test_a_command_cannot_open_the_folder_of_someone_in_another_company(self):
        out = self.run_command("cat /var/lib/agentd/tenants/zed/ann/shop/config.py; echo x > /var/lib/agentd/tenants/zed/ann/shop/planted; ls /var/lib/agentd/tenants/zed")
        self.assertEqual(out.count("Permission denied"), 3, out)

    def test_a_command_cannot_open_the_folder_of_a_colleague(self):
        out = self.run_command("ls /var/lib/agentd/tenants/acme/root; cat /var/lib/agentd/tenants/acme/root/shop/config.py")
        self.assertEqual(out.count("Permission denied"), 2, out)

    def test_a_command_can_work_in_its_own_folder(self):
        self.assertIn("TAX_RATE", self.run_command("cat shop/config.py 2>/dev/null || cat config.py"))
        self.assertIn("OK", self.run_command("echo OK > mine.txt && cat mine.txt"))

    def test_a_command_cannot_change_the_system_or_the_code(self):
        out = self.run_command("echo x > /etc/x; echo x > /app/service/x")
        self.assertEqual(out.count("Read-only file system"), 2, out)

    # the way out
    def test_the_proxy_refuses_a_host_that_is_not_on_the_list(self):
        script = ("import socket\ns = socket.create_connection(('egress', 3128), timeout=5)\n"
                  "s.sendall(b'CONNECT example.com:443 HTTP/1.1\\r\\nHost: x\\r\\n\\r\\n')\nprint(s.recv(100).split(b'\\r\\n')[0].decode())")
        self.assertIn("403", self.x("agentd", "python3", "-c", script).stdout)

    def test_the_proxy_lets_the_listed_host_through(self):
        script = ("import socket\ns = socket.create_connection(('egress', 3128), timeout=5)\n"
                  "s.sendall(b'CONNECT api.deepseek.com:443 HTTP/1.1\\r\\nHost: x\\r\\n\\r\\n')\nprint(s.recv(100).split(b'\\r\\n')[0].decode())")
        self.assertNotIn("403", self.x("agentd", "python3", "-c", script).stdout)       # 200, or 502 if this machine has no internet

    def test_the_service_container_has_no_route_to_the_internet(self):
        script = ("import socket\ntry:\n    socket.create_connection(('1.1.1.1', 443), timeout=4)\n    print('CONNECTED')\n"
                  "except OSError as e:\n    print('blocked', type(e).__name__)")
        self.assertIn("blocked", self.x("agentd", "python3", "-c", script).stdout)

    def test_the_service_container_has_exactly_the_capabilities_it_was_given(self):
        out = self.x("agentd", "sh", "-c", "grep CapEff /proc/1/status").stdout
        self.assertEqual(int(out.split()[1], 16), CAPS)

    # a restart
    def test_zz_after_the_container_is_killed_and_started_the_people_and_their_tokens_are_still_there(self):
        compose(self.project, "kill", "agentd", env=self.env)
        compose(self.project, "up", "-d", env=self.env)
        self.assertTrue(wait_for_service(self.port))
        self.assertEqual(get(self.port, "/sessions", self.tokens["lin"]), 200)


if __name__ == "__main__":
    unittest.main(verbosity=1)
