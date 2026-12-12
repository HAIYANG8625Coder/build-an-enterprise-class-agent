"""Episode 7: the log says who did what and whether it was allowed, and shows when it was changed."""
import json
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import stack  # noqa: E402
from stack import Stack, call, script  # noqa: E402

import audit  # noqa: E402
import watch  # noqa: E402

OPEN = dict(stack.POLICY, rules={"allow": ["Read(*)", "Edit(*)", "Bash(echo *)", "Bash(python3 *)"], "deny": ["Bash(curl *)"]})


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def now(self):
        return self.t


class Chain(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = os.path.realpath(self.tmp.name)
        self.clock = Clock()
        self.book = audit.Book(self.home, self.clock)
        for i in range(6):
            self.add(i)

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, i, tenant="acme"):
        return self.book.append(tenant, type="tool_decision", source="service", user="lin@" + tenant,
                                tool="read_file", target="file%d" % i, decision="allow")

    def file(self, tenant="acme"):
        folder = os.path.join(self.home, "audit", tenant)
        return os.path.join(folder, sorted(os.listdir(folder))[0])

    def lines(self):
        with open(self.file()) as f:
            return f.readlines()

    def put(self, lines):
        with open(self.file(), "w") as f:
            f.writelines(lines)

    def broken(self, tenant="acme"):
        return self.book.verify(tenant)["broken_at"]

    def test_a_whole_log_checks_out(self):
        self.assertEqual((self.book.verify("acme")["ok"], self.book.verify("acme")["checked"]), (True, 6))

    def test_an_edited_line_is_found_at_its_number(self):
        lines = self.lines()
        lines[2] = lines[2].replace('"allow"', '"deny"')
        self.put(lines)
        self.assertEqual(self.broken(), 3)

    def test_an_edit_with_a_new_hash_breaks_the_next_line(self):
        lines = self.lines()
        event = json.loads(lines[2])
        event["target"] = "other"
        event["hash"] = audit.line_hash(event)
        lines[2] = json.dumps(event, sort_keys=True) + "\n"
        self.put(lines)
        self.assertEqual(self.broken(), 4)

    def test_a_removed_line_is_found(self):
        lines = self.lines()
        del lines[3]
        self.put(lines)
        self.assertEqual(self.broken(), 4)

    def test_a_cut_end_needs_the_anchor(self):
        self.put(self.lines()[:4])
        self.assertTrue(audit.verify(os.path.join(self.home, "audit", "acme"), None)["ok"])
        self.assertFalse(self.book.verify("acme")["ok"])

    def test_a_deleted_log_is_found(self):
        shutil.rmtree(os.path.join(self.home, "audit", "acme"))
        self.assertFalse(self.book.verify("acme")["ok"])

    def test_a_missing_anchor_is_found(self):
        os.remove(os.path.join(self.home, "anchors", "acme"))
        self.assertFalse(self.book.verify("acme")["ok"])

    def test_a_missing_first_day_is_found(self):
        self.clock.t += 86400
        self.add(7)
        os.remove(self.file())
        self.assertEqual(self.broken(), 1)

    def test_a_broken_log_gets_no_new_lines_and_other_tenants_still_do(self):
        self.add(0, "beta")
        self.put(self.lines()[:4])
        again = audit.Book(self.home, self.clock)
        with self.assertRaises(audit.AuditError):
            again.append("acme", type="prompt", source="service")
        again.append("beta", type="prompt", source="service")
        self.assertEqual(len(self.lines()), 4)

    def test_a_newline_in_a_field_cannot_make_a_second_line(self):
        self.book.append("acme", type="tool_decision", source="service", target='x\n{"n":8,"decision":"allow"}')
        self.assertEqual((len(self.lines()), self.book.verify("acme")["ok"]), (7, True))

    def test_a_long_field_is_cut(self):
        self.book.append("acme", type="prompt", source="service", target="x" * 10000)
        self.assertEqual(len(self.book.events("acme")[-1]["target"]), audit.LONGEST)

    def test_a_tenant_name_cannot_leave_the_log_folder(self):
        for name in ("../x", "a/b", ".."):
            with self.assertRaises(ValueError):
                self.book.append(name, type="prompt", source="service")

    def test_a_source_must_be_one_of_three(self):
        with self.assertRaises(audit.AuditError):
            self.book.append("acme", type="prompt", source="me")


class ThroughTheService(unittest.TestCase):
    def setUp(self):
        self.s = Stack(company=OPEN)

    def tearDown(self):
        self.s.close()

    def run_one(self, *steps, user="lin"):
        self.s.model.answer = script(*steps)
        return self.s.say(self.s.session(user), "please do it, password PLUM", user=user)

    def log(self, kind=None):
        return [e for e in self.s.service.book.events("acme") if kind is None or e["type"] == kind]

    def raw(self):
        folder = os.path.join(self.s.home, "audit", "acme")
        return b"".join(audit.read(folder)).decode()

    def test_a_change_to_a_file_can_be_answered_from_the_log(self):
        stack.write(self.s.project(), "make.py", "open('new.txt', 'w').write('SECRET-TEXT')\n")
        self.run_one(call("run_bash", command="python3 make.py"))
        decision = self.log("tool_decision")[0]
        self.assertEqual((decision["user"], decision["decision"], decision["tool"]), ("lin@acme", "allow", "run_bash"))
        self.assertEqual([e["target"] for e in self.log("file_changed")], ["shop/new.txt"])

    def test_no_content_is_written(self):
        self.run_one(call("run_bash", command="echo SECRET-TEXT"))
        for text in ("SECRET-TEXT", "PLUM", "please do it", "echo SECRET"):      # the rule that allowed it is there
            self.assertNotIn(text, self.raw())

    def test_a_refused_call_is_written_with_its_rule(self):
        self.run_one(call("run_bash", command="curl http://example.invalid"))
        decision = self.log("tool_decision")[0]
        self.assertEqual(decision["decision"], "deny")
        self.assertIn("curl", decision["rule"])

    def test_three_writers_are_marked(self):
        self.run_one(call("run_bash", command="echo hi"))
        self.assertEqual({e["source"] for e in self.log()}, {"service", "proxy", "engine"})

    def test_an_honest_engine_matches(self):
        self.run_one(call("run_bash", command="echo hi"), call("read_file", path="README.md"))
        self.assertEqual((self.log("mismatch"), self.log("unexplained_change")), ([], []))

    def test_a_call_that_cannot_be_recorded_does_not_run(self):
        book, real = self.s.service.book, self.s.service.book.append

        def fail(tenant, **fields):
            if fields["type"] == "tool_decision":
                raise OSError("disk full")
            return real(tenant, **fields)
        stack.write(self.s.project(), "make.py", "open('made.txt', 'w').write('x')\n")
        made = os.path.join(self.s.project(), "made.txt")
        self.run_one(call("run_bash", command="python3 make.py"))
        self.assertTrue(os.path.exists(made))          # the control: with a working log this call does run
        os.remove(made)
        book.append = fail
        self.run_one(call("run_bash", command="python3 make.py"))
        self.assertFalse(os.path.exists(made))

    def test_a_message_is_refused_when_the_log_is_broken(self):
        self.run_one()
        session = self.s.session()
        os.remove(os.path.join(self.s.home, "anchors", "acme"))
        self.s.service.book.heads.clear()
        status, _ = self.s.http("POST", "/sessions/%s/messages" % session, {"text": "go"})
        self.assertEqual(status, 503)

    def test_only_an_admin_reads_and_checks(self):
        self.run_one()
        self.assertEqual(self.s.http("GET", "/audit", user="lin")[0], 403)
        self.assertEqual(self.s.http("POST", "/audit/verify", user="lin")[0], 403)
        self.assertEqual(self.s.http("POST", "/audit/verify", user="root")[1]["ok"], True)
        events = self.s.http("GET", "/audit", user="root")[1]["events"]
        self.assertEqual({e["tenant"] for e in events}, {"acme"})

    def test_a_bad_token_is_written_without_the_token(self):
        self.s.http("GET", "/sessions", user="stolen-token-123")
        events = self.s.service.book.events(audit.SERVICE)
        self.assertEqual(events[-1]["type"], "refused")
        self.assertNotIn("stolen-token-123", json.dumps(events))


class TheChecksItself(unittest.TestCase):
    def test_the_attacks_on_the_files_and_on_the_service(self):
        sys.path.insert(0, os.path.dirname(HERE))
        import auditattacks
        rows = auditattacks.run_files()
        self.assertEqual([sum(r[k] for r in rows) for k in ("plain", "chain", "anchor")], [0, 5, 9])
        self.assertEqual([r["result"] for r in auditattacks.run_service()],
                         ["stopped"] * 5 + ["noticed"] * 2 + ["missed"] * 2)


class Watch(unittest.TestCase):
    def test_changes_are_seen(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("a", "b"):
                stack.write(d, name, name)
            before = watch.snapshot(d)
            stack.write(d, "a", "changed")
            stack.write(d, "c", "new")
            os.remove(os.path.join(d, "b"))
            stack.write(d, "tmp/x", "temp")
            self.assertEqual(watch.changed(before, watch.snapshot(d)), ["a", "b", "c"])


if __name__ == "__main__":
    unittest.main()
