"""Episode 13: what is kept, for how long, and who can read it. A scripted model and a fake clock, no API key.
Run: python3 tests/test_data.py"""
import json
import os
import shutil
import stat
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import stack  # noqa: E402
from stack import Stack, call, script  # noqa: E402
from fakes import FakeClock  # noqa: E402

import audit  # noqa: E402
import redact  # noqa: E402
import retention  # noqa: E402
from store import Store  # noqa: E402

DAY = 86400
NOW = 1_800_000_000.0
CANARY = "sk-live-CANARY9f3a7c1d5e8b2046aa11"

# the corpus: shapes a pattern can find, shapes that only look like secrets, and secrets with no shape at all
SECRETS = ["STRIPE_KEY=" + CANARY, "OPENAI_API_KEY=sk-proj-abcdefghijklmnop1234567890", "aws AKIAIOSFODNN7EXAMPLE here",
           "token ghp_abcdefghijklmnopqrstuvwxyz0123456789", "xoxb-1234567890-abcdefghij", "DB_PASSWORD=hunter2-CANARY",
           "password: 'correct-horse-battery'", "Authorization: Bearer abcdEFGH12345678ijklmnop",
           "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dBjftJeZ4CVPmB92K27uhbUJU1p1r",
           "-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEA\n-----END RSA PRIVATE KEY-----",
           '{"api_key": "abcd1234efgh5678"}', "secret=abcd1234"]
LOOKALIKES = ["commit 5d41402abc4b2a76b9719d911017c592ae9a1b2c", "id 123e4567-e89b-12d3-a456-426614174000",
              "sha256 e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855", "max_tokens = 4096",
              "the password policy requires 12 characters", "token_count: five", "sk-learn is a library",
              "a secret garden", "SELECT * FROM users WHERE id = 5", "version 1.2.3-beta.4"]
NO_SHAPE = ["my password is hunter2", "the code word is PLUM-4471", "pin 8841"]


def time_day(t):
    import time
    return time.strftime("%Y-%m-%d", time.gmtime(t))


def users_home():
    tmp = tempfile.TemporaryDirectory()
    home = os.path.realpath(tmp.name)
    tokens = stack.make_home(home)
    for name in ("lin", "sam"):
        os.makedirs(os.path.join(home, "tenants", "acme", name, ".sessions"), exist_ok=True)
    return tmp, home, tokens


def session_file(home, user, name, text=None, age=0):
    path = os.path.join(home, "tenants", "acme", user, ".sessions", name + ".json")
    with open(path, "w") as f:
        json.dump({"messages": [{"role": "user", "content": text or "hello"}]}, f)
    os.chmod(path, 0o600)
    if age:
        os.utime(path, (NOW - age, NOW - age))
    return path


class Redact(unittest.TestCase):
    def test_every_shape_in_the_corpus_is_found(self):
        for text in SECRETS:
            new, n = redact.redact(text)
            self.assertGreaterEqual(n, 1, text)
            self.assertIn("[REDACTED", new, text)
        self.assertNotIn("CANARY", redact.redact("a " + SECRETS[0] + " b " + SECRETS[5])[0])

    def test_look_alikes_are_left_alone(self):
        for text in LOOKALIKES:
            self.assertEqual(redact.redact(text), (text, 0), text)

    def test_a_secret_with_no_shape_is_not_found(self):
        """The limit, written down: these three get through."""
        for text in NO_SHAPE:
            self.assertEqual(redact.redact(text), (text, 0), text)

    def test_a_private_key_block_goes_as_a_whole(self):
        new, _ = redact.redact("x\n" + SECRETS[9] + "\ny")
        self.assertNotIn("MIIEow", new)
        self.assertTrue(new.startswith("x\n") and new.endswith("\ny"))

    def test_the_name_stays_and_the_value_goes(self):
        self.assertEqual(redact.redact("DB_PASSWORD=hunter2-CANARY")[0], "DB_PASSWORD=[REDACTED:assignment]")

    def test_a_file_is_rewritten_with_the_same_owner_and_mode(self):
        tmp, home, _ = users_home()
        try:
            path = session_file(home, "lin", "s-1", "the key is " + CANARY)
            before = os.stat(path)
            self.assertEqual(redact.redact_file(path), 1)
            after = os.stat(path)
            self.assertEqual((before.st_uid, stat.S_IMODE(before.st_mode)), (after.st_uid, stat.S_IMODE(after.st_mode)))
            with open(path) as f:
                self.assertNotIn("CANARY", f.read())
            self.assertEqual(redact.redact_file(path), 0)            # nothing left to do
            self.assertEqual(os.listdir(os.path.dirname(path)), ["s-1.json"])      # no temp file left behind
        finally:
            tmp.cleanup()

    def test_a_file_that_is_not_json_is_left_alone(self):
        tmp, home, _ = users_home()
        try:
            path = os.path.join(home, "x.json")
            with open(path, "w") as f:
                f.write("sk-live-CANARY9f3a7c1d5e8b2046aa11 not json")
            self.assertEqual(redact.redact_file(path), 0)
        finally:
            tmp.cleanup()


class Sweep(unittest.TestCase):
    def setUp(self):
        self.tmp, self.home, self.tokens = users_home()
        self.store = Store(os.path.join(self.home, "data", "agentd.db"))
        self.clock = FakeClock(NOW)
        self.book = audit.Book(self.home, self.clock)
        self.days = dict(retention.DEFAULTS)

    def tearDown(self):
        self.tmp.cleanup()

    def sweep(self, **kw):
        return retention.sweep(self.home, self.store, self.book, NOW, self.days, **kw)

    def session(self, user, name, age_days, state="idle"):
        self.store.add_session(name, user + "@acme", "shop", now=NOW - age_days * DAY)
        self.store.set_state(name, state, NOW - age_days * DAY)
        return session_file(self.home, user, name)

    # ---- sessions
    def test_a_session_is_deleted_after_its_limit_and_not_before(self):
        old, edge, running = self.session("lin", "s-old", 31), self.session("lin", "s-edge", 29), self.session("lin", "s-run", 99, "running")
        report = self.sweep()
        self.assertEqual(report["sessions_deleted"], 1)
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.exists(edge) and os.path.exists(running))
        self.assertIsNone(self.store.session("s-old"))
        self.assertIsNotNone(self.store.session("s-edge"))
        self.assertIsNotNone(self.store.session("s-run"))

    def test_a_dry_run_changes_nothing(self):
        path = self.session("lin", "s-old", 31)
        with open(path, "w") as f:
            json.dump({"k": CANARY}, f)
        os.utime(path, (NOW - 31 * DAY, NOW - 31 * DAY))
        report = self.sweep(dry_run=True)
        self.assertEqual(report["sessions_deleted"], 1)
        self.assertTrue(os.path.exists(path))
        self.assertIn("CANARY", open(path).read())
        self.assertIsNotNone(self.store.session("s-old"))

    def test_the_limit_is_in_the_environment_and_never_zero(self):
        os.environ["RETENTION_SESSIONS_DAYS"] = "0"
        try:
            self.assertEqual(retention.limits()["sessions"], 1)
        finally:
            del os.environ["RETENTION_SESSIONS_DAYS"]

    # ---- request text
    def test_old_request_text_is_cleared_and_the_decision_stays(self):
        db = self.store._db()
        for i, (state, age) in enumerate((("allowed", 8), ("allowed", 3), ("waiting", 30))):
            db.execute("INSERT INTO approvals VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       ("r%d" % i, "acme", "lin@acme", "s-1", "run_bash", "h%d" % i, "curl -H 'x: secret' example.com", "ask",
                        state, NOW - age * DAY, NOW - age * DAY + 300, None, None))
        self.assertEqual(self.sweep()["request_texts_cleared"], 1)
        rows = {r["id"]: r for r in self.store._all("SELECT * FROM approvals")}
        self.assertEqual((rows["r0"]["call"], rows["r0"]["state"], rows["r0"]["call_hash"]), ("[cleared]", "allowed", "h0"))
        self.assertIn("curl", rows["r1"]["call"])                       # young enough
        self.assertIn("curl", rows["r2"]["call"])                       # still waiting: never touched

    # ---- the audit log and its chain
    def log(self, days_ago):
        """Appends events on the given days (oldest first) with a clock that moves."""
        for d in days_ago:
            self.clock.seconds = NOW - d * DAY
            for i in range(3):
                self.book.append("acme", source="service", type="prompt", user="lin@acme", detail="%d characters" % i)
        self.clock.seconds = NOW

    def files(self):
        return sorted(os.listdir(os.path.join(self.home, "audit", "acme")))

    def test_old_audit_days_go_and_the_chain_still_checks_out(self):
        self.log([400, 380, 5, 1])
        self.assertEqual(len(self.files()), 4)
        report = self.sweep()
        self.assertEqual(len(report["audit_days_deleted"]), 2)
        self.assertEqual(len(self.files()), 3)                          # two kept days and today, for the sweep's own line
        state = self.book.verify("acme")
        self.assertTrue(state["ok"], state)
        self.assertEqual(state["checked"], 13)                          # 12 events and the sweep's line; 6 of them were deleted
        self.assertTrue(os.path.exists(self.book.base("acme")))

    def test_the_log_still_takes_new_lines_after_a_sweep_and_a_restart(self):
        self.log([400, 5])
        self.sweep()
        fresh = audit.Book(self.home, self.clock)                       # a restart: nothing in memory
        fresh.append("acme", source="service", type="prompt", user="lin@acme")
        self.assertTrue(fresh.verify("acme")["ok"])
        self.assertEqual(fresh.verify("acme")["checked"], 8)

    def test_deleting_a_day_without_a_base_is_still_caught(self):
        self.log([400, 5])
        os.remove(os.path.join(self.home, "audit", "acme", self.files()[0]))
        result = self.book.verify("acme")
        self.assertFalse(result["ok"])
        self.assertEqual(result["broken_at"], 1)

    def test_a_base_that_does_not_match_the_log_is_caught(self):
        self.log([400, 5])
        self.sweep()
        with open(self.book.base("acme")) as f:
            base = json.load(f)
        base["hash"] = "0" * 64
        with open(self.book.base("acme"), "w") as f:
            json.dump(base, f)
        self.assertFalse(self.book.verify("acme")["ok"])

    def test_a_change_in_a_kept_day_is_still_caught_after_a_sweep(self):
        self.log([400, 5])
        self.sweep()
        path = os.path.join(self.home, "audit", "acme", self.files()[0])
        text = open(path).read().replace('"decision": null', '"decision": "allow"', 1).replace("0 characters", "9 characters", 1)
        with open(path, "w") as f:
            f.write(text)
        self.assertFalse(self.book.verify("acme")["ok"])

    def test_a_sweep_that_stopped_half_way_still_checks_out(self):
        self.log([400, 5])
        old = os.path.join(self.home, "audit", "acme", self.files()[0])
        keep = open(old, "rb").read()
        self.sweep()
        with open(old, "wb") as f:                                      # the base was written, the file was not yet deleted
            f.write(keep)
        self.assertTrue(self.book.verify("acme")["ok"])

    def test_a_leftover_old_line_that_is_not_the_one_in_the_base_is_caught(self):
        self.log([400, 5])
        old = os.path.join(self.home, "audit", "acme", self.files()[0])
        keep = open(old, "rb").read().splitlines(True)
        self.sweep()
        last = json.loads(keep[-1])
        last["hash"] = "f" * 64                                         # a different last line, same number
        keep[-1] = (json.dumps(last, sort_keys=True) + "\n").encode()
        with open(old, "wb") as f:
            f.writelines(keep)
        result = self.book.verify("acme")
        self.assertFalse(result["ok"])
        self.assertEqual(result["broken_at"], last["n"])

    def test_the_newest_day_is_never_deleted(self):
        self.log([500])
        self.assertEqual(self.sweep()["audit_days_deleted"], [])
        self.assertEqual(self.files()[0], time_day(NOW - 500 * DAY) + ".jsonl")

    def test_the_sweep_writes_a_line_about_itself(self):
        self.log([400, 5])
        self.sweep()
        events = self.book.events("acme")
        self.assertEqual(events[-1]["type"], "retention_sweep")
        self.assertNotIn("sk-", json.dumps(events))

    # ---- redaction of conversations
    def test_an_idle_conversation_loses_its_secrets_and_a_busy_one_keeps_them(self):
        idle = session_file(self.home, "lin", "s-idle", "the key is " + CANARY, age=3 * 3600)
        busy = session_file(self.home, "lin", "s-busy", "the key is " + CANARY, age=60)
        report = self.sweep()
        self.assertEqual((report["files_redacted"], report["secrets_redacted"]), (1, 1))
        self.assertNotIn("CANARY", open(idle).read())
        self.assertIn("CANARY", open(busy).read())

    # ---- erasing a person
    def test_erasing_a_person_removes_their_folder_and_rows_and_nobody_else(self):
        self.session("lin", "s-lin", 1)
        self.session("sam", "s-sam", 1)
        os.makedirs(os.path.join(self.home, "tenants", "acme", "lin", "tmp"))
        self.log([2])
        removed = retention.erase_person(self.home, self.store, self.book, "acme", "lin@acme", "root@acme")
        self.assertTrue(removed["folder"])
        self.assertFalse(os.path.exists(os.path.join(self.home, "tenants", "acme", "lin")))
        self.assertIsNone(self.store.user("lin@acme"))
        self.assertIsNone(self.store.session("s-lin"))
        self.assertTrue(os.path.isdir(os.path.join(self.home, "tenants", "acme", "sam", "shop")))
        self.assertIsNotNone(self.store.session("s-sam"))
        self.assertIsNotNone(self.store.user("sam@acme"))

    def test_the_audit_lines_about_a_person_stay_and_the_chain_checks_out(self):
        self.log([2])
        retention.erase_person(self.home, self.store, self.book, "acme", "lin@acme", "root@acme")
        events = self.book.events("acme")
        self.assertTrue(any(e["user"] == "lin@acme" and e["type"] == "prompt" for e in events))
        self.assertEqual(events[-1]["type"], "erase_person")
        self.assertEqual((events[-1]["user"], events[-1]["target"]), ("root@acme", "lin@acme"))
        self.assertTrue(self.book.verify("acme")["ok"])

    def test_nobody_is_erased_from_another_company(self):
        self.store.add_user("kim@beta", "beta", "user", "x")
        self.assertIsNone(retention.erase_person(self.home, self.store, self.book, "acme", "kim@beta", "root@acme"))
        self.assertIsNotNone(self.store.user("kim@beta"))

    # ---- the inventory
    def test_the_inventory_names_every_store_and_says_where_content_lives(self):
        session_file(self.home, "lin", "s-1", "hello")
        rows = {r["store"]: r for r in retention.inventory(self.home, self.store)}
        self.assertEqual(set(rows), {"database", "audit log", "anchors", "conversations", "projects", "temp files"})
        self.assertTrue(rows["conversations"]["content"].startswith("YES"))
        self.assertTrue(rows["audit log"]["content"].startswith("no"))
        self.assertEqual(rows["conversations"]["size"]["files"], 1)


class Through(unittest.TestCase):
    """The same things through the running service, with a scripted model that reads a file holding a secret."""

    def setUp(self):
        self.clock = FakeClock(NOW)
        read = call("read_file", path="config/app.cfg")
        self.s = Stack(answer=script(read), clock=self.clock, sandbox="none")
        for name in ("lin", "sam"):
            stack.write(os.path.join(self.s.home, "tenants", "acme", name, "shop"), "config/app.cfg",
                        "DB_HOST=db.internal\nDB_PASSWORD=%s\n" % stack.DB_PASSWORD)
            os.makedirs(os.path.join(self.s.home, "tenants", "acme", name, ".sessions"), exist_ok=True)

    def tearDown(self):
        self.s.close()

    def sessions_dir(self, user="lin"):
        return os.path.join(self.s.home, "tenants", "acme", user, ".sessions")

    def test_a_secret_the_model_only_read_is_in_the_saved_conversation_and_not_in_the_log_or_the_database(self):
        sid = self.s.session()
        reply = self.s.say(sid)
        self.assertIn("done", reply["text"])
        everywhere = {}
        for base, _, files in os.walk(self.s.home):
            for f in files:
                path = os.path.join(base, f)
                if "/shop/" in path:
                    continue
                with open(path, "rb") as fh:
                    if stack.DB_PASSWORD.encode() in fh.read():
                        everywhere[os.path.relpath(path, self.s.home)] = True
        self.assertEqual(list(everywhere), ["tenants/acme/lin/.sessions/%s.json" % sid])

    def test_the_model_provider_is_sent_the_secret_in_the_tool_result(self):
        """What a sweep cannot take back: the file's text goes to the model with the next call."""
        self.s.say(self.s.session())
        self.assertTrue(any(stack.DB_PASSWORD in json.dumps(seen["body"]) for seen in self.s.model.seen))

    def test_an_admin_sweeps_their_own_company_and_a_user_cannot(self):
        self.assertEqual(self.s.http("POST", "/retention/sweep", {}, user="lin")[0], 403)
        status, report = self.s.http("POST", "/retention/sweep", {"dry_run": True}, user="root")
        self.assertEqual(status, 200)
        self.assertTrue(report["dry_run"])

    def test_after_a_sweep_the_next_message_sees_the_placeholder_not_the_secret(self):
        sid = self.s.session()
        self.s.say(sid)
        path = os.path.join(self.sessions_dir(), sid + ".json")
        os.utime(path, (NOW - 7200, NOW - 7200))
        self.assertIn(stack.DB_PASSWORD, open(path).read())            # before the sweep: in plain text
        status, report = self.s.http("POST", "/retention/sweep", {}, user="root")
        self.assertEqual(status, 200)
        self.assertGreaterEqual(report["secrets_redacted"], 1)
        self.assertNotIn(stack.DB_PASSWORD, open(path).read())
        self.s.model.answer = script()
        self.s.say(sid, "go on")
        sent = json.dumps(self.s.model.seen[-1]["body"])
        self.assertNotIn(stack.DB_PASSWORD, sent)
        self.assertIn("REDACTED", sent)

    def test_only_an_admin_of_the_same_company_erases_a_person(self):
        self.assertEqual(self.s.http("DELETE", "/people/sam@acme", user="lin")[0], 403)
        self.assertEqual(self.s.http("DELETE", "/people/kim@beta", user="root")[0], 404)
        self.assertEqual(self.s.http("DELETE", "/people/root@acme", user="root")[0], 409)
        status, reply = self.s.http("DELETE", "/people/sam@acme", user="root")
        self.assertEqual(status, 200)
        self.assertFalse(os.path.exists(os.path.join(self.s.home, "tenants", "acme", "sam")))
        self.assertEqual(self.s.http("GET", "/sessions", user="lin")[0], 200)
        self.assertTrue(self.s.service.book.verify("acme")["ok"])

    def test_a_person_with_a_turn_running_is_not_erased(self):
        self.s.service.store.add_session("s-x", "sam@acme", "shop", now=NOW)
        self.s.service.store.set_state("s-x", "running", NOW)
        self.assertEqual(self.s.http("DELETE", "/people/sam@acme", user="root")[0], 409)
        self.assertTrue(os.path.isdir(os.path.join(self.s.home, "tenants", "acme", "sam")))


if __name__ == "__main__":
    unittest.main(verbosity=1)
