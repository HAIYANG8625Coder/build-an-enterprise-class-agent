"""Episode 10: what happens when something fails. A provider that errors, a turn that takes too long, a process that dies,
a session left alone. A scripted model and a fake clock, no API key. The engine really runs in its own process.
Run: python3 tests/test_failures.py"""
import json
import os
import threading
import time
import unittest
from unittest import mock

import stack
import agentd
import runner
from fakes import FakeClock
from stack import Stack, call, script
from runner import PolicyRunner

EDIT = ("edit_file", {"path": "tests/new.py", "old_text": "pass", "new_text": "print('step one')"})


def flaky(inner, model, failures, status=529):
    """The first `failures` requests get an error status instead of an answer; then the script goes on."""
    left = [failures]

    def answer(body):
        if left[0]:
            left[0] -= 1
            model.status = status
            return [{"type": "text", "text": "overloaded"}]
        model.status = 200
        return inner(body)
    return answer


class Base(unittest.TestCase):
    def setUp(self):
        self.s = Stack(PolicyRunner)
        stack.write(self.s.project(), "tests/new.py", "pass\n")
        self.session_file = None

    def tearDown(self):
        self.s.close()

    def post(self, session, text="go"):
        return self.s.http("POST", "/sessions/%s/messages" % session, {"text": text})

    def saved(self, session):
        path = os.path.join(os.path.dirname(self.s.project()), ".sessions", session + ".json")
        with open(path, encoding="utf-8") as f:
            return json.load(f)


class ModelCall(Base):
    """Level 1: one call to the model."""

    def test_a_provider_error_is_retried_and_the_turn_finishes(self):
        self.s.model.answer = flaky(script(call("read_file", path="tests/new.py")), self.s.model, failures=2)
        reply = self.s.say(self.s.session())
        self.assertIn("done", reply["text"])
        self.assertEqual(len(self.s.model.seen), 4)            # two errors, the read, the end

    def test_after_the_last_retry_the_user_is_told_how_to_go_on(self):
        self.s.model.answer = flaky(script(), self.s.model, failures=100)
        with mock.patch.object(runner, "MODEL_RETRIES", "1"):
            session = self.s.session()
            status, reply = self.post(session)
        self.assertEqual(status, 502)
        self.assertTrue(reply["interrupted"])
        self.assertEqual(reply["resume"], "POST /sessions/%s/resume" % session)
        self.assertEqual(len(self.s.model.seen), 2)             # one try and one retry
        self.assertEqual(self.s.http("GET", "/sessions/" + session)[1]["state"], "interrupted")

    def test_a_retry_after_a_timeout_is_charged_the_worst_case_again(self):
        """A call that got no answer may have been billed, so each try counts. A provider that hangs costs one hold per try."""
        import keyproxy
        release = threading.Event()
        self.s.model.answer = lambda body: (release.wait(5), [{"type": "text", "text": "late"}])[1]
        with mock.patch.object(runner, "MODEL_RETRIES", "1"), mock.patch.object(keyproxy, "UPSTREAM_SECONDS", 1):
            status, _ = self.post(self.s.session())
        release.set()
        self.assertEqual(status, 502)
        proxy = self.s.service.runner.proxy
        row = self.s.service.store.spend("lin@acme", proxy.budget.day())
        self.assertEqual((row["calls"], row["estimated_calls"]), (2, 2))       # one try, one retry, both at the worst case

    def test_the_retry_count_reaches_the_engine(self):
        env = self.s.service.runner.environment(self.s.home, "tok")
        self.assertEqual(env["MODEL_RETRIES"], runner.MODEL_RETRIES)
        self.assertEqual(env["MODEL_CALL_SECONDS"], runner.MODEL_CALL_SECONDS)


class Turn(Base):
    """Level 2: one message, many calls. A turn that stops halfway keeps what it finished."""

    def stall_after_one_step(self, seconds):
        """The model reads and edits a file, then the next request hangs for `seconds`."""
        steps = [call("read_file", path="tests/new.py"), call(*EDIT[:1], **EDIT[1])]
        done = threading.Event()

        def answer(body):
            if steps:
                return steps.pop(0)
            done.wait(seconds)
            return [{"type": "text", "text": "late"}]
        self.s.model.answer = answer
        return done

    def test_a_turn_that_takes_too_long_is_stopped_and_what_it_finished_is_saved(self):
        done = self.stall_after_one_step(30)
        session = self.s.session()
        with mock.patch.object(runner, "TURN_SECONDS", 3):
            started = time.time()
            status, reply = self.post(session)
        done.set()
        self.assertEqual(status, 502)
        self.assertLess(time.time() - started, 15)
        self.assertIn("took longer than 3 seconds", reply["message"])
        saved = self.saved(session)                                # the first finished round is on disk
        kinds = [(m["role"], [b["type"] for b in m["content"]] if isinstance(m["content"], list) else "text") for m in saved]
        self.assertEqual(kinds[-2:], [("assistant", ["tool_use"]), ("user", ["tool_result"])])
        with open(os.path.join(self.s.project(), "tests/new.py"), encoding="utf-8") as f:
            self.assertIn("step one", f.read())                    # and the file change really happened

    def test_resume_continues_from_the_saved_step_and_keeps_the_roles_in_turn(self):
        done = self.stall_after_one_step(30)
        session = self.s.session()
        with mock.patch.object(runner, "TURN_SECONDS", 3):
            self.post(session)
        done.set()
        self.s.model.answer = script()                             # a healthy model now
        before = len(self.s.model.seen)
        status, reply = self.s.http("POST", "/sessions/%s/resume" % session)
        self.assertEqual(status, 200)
        request = self.s.model.seen[before]["body"]["messages"]
        roles = [m["role"] for m in request]
        self.assertTrue(all(a != b for a, b in zip(roles, roles[1:])), roles)     # never two of the same role in a row
        last = request[-1]["content"]
        self.assertEqual([b["type"] for b in last], ["tool_result", "text"])
        self.assertIn("cut off", last[1]["text"])
        self.assertTrue(any(isinstance(m["content"], list) and m["content"][0].get("type") == "tool_use"
                            for m in request if m["role"] == "assistant"))              # the earlier step is still there
        self.assertEqual(self.s.http("GET", "/sessions/" + session)[1]["state"], "idle")

    def test_resume_with_nothing_interrupted_is_refused(self):
        session = self.s.session()
        status, reply = self.s.http("POST", "/sessions/%s/resume" % session)
        self.assertEqual((status, reply["error"]), (409, "nothing_to_resume"))

    def test_nobody_else_can_resume_a_session(self):
        session = self.s.session()
        self.s.store = self.s.service.store
        status, _ = self.s.http("POST", "/sessions/%s/resume" % session, user="sam")
        self.assertEqual(status, 404)

    def test_the_audit_log_shows_the_failure_and_the_resume(self):
        done = self.stall_after_one_step(30)
        session = self.s.session()
        with mock.patch.object(runner, "TURN_SECONDS", 3):
            self.post(session)
        done.set()
        self.s.model.answer = script()
        self.s.http("POST", "/sessions/%s/resume" % session)
        events = self.s.service.book.events("acme")
        mine = [(e["type"], e.get("decision")) for e in events if e.get("session") == session]
        self.assertIn(("message_end", "error"), mine)
        self.assertIn(("session_resumed", None), mine)
        self.assertEqual(mine[-1], ("message_end", "ok"))


class Session(Base):
    """Level 3: a whole session."""

    def test_a_session_left_alone_too_long_is_closed(self):
        clock = FakeClock(1_800_000_000)
        self.s.service.clock, self.s.service.idle_seconds = clock, 3600
        session = self.s.session()
        self.assertEqual(self.post(session)[0], 200)
        clock.advance(3601)
        status, reply = self.post(session)
        self.assertEqual((status, reply["error"]), (410, "session_expired"))
        self.assertTrue(any(e["type"] == "session_expired" for e in self.s.service.book.events("acme")))
        self.assertEqual(self.post(self.s.session())[0], 200)         # a new session works

    def test_a_message_inside_the_idle_time_keeps_the_session_alive(self):
        clock = FakeClock(1_800_000_000)
        self.s.service.clock, self.s.service.idle_seconds = clock, 3600
        session = self.s.session()
        for _ in range(3):
            clock.advance(3000)                                       # each wait is under the limit; the total is not
            self.assertEqual(self.post(session)[0], 200)

    def test_a_restart_marks_a_turn_that_was_running_as_interrupted(self):
        session = self.s.session()
        self.s.service.store.set_state(session, "running", time.time())
        second = agentd.Service(0, self.s.home, PolicyRunner("stub", self.s.url, stack.KEY))
        try:
            self.assertEqual(second.store.session(session)["state"], "interrupted")
            self.assertTrue(any(e["type"] == "turn_interrupted" and e.get("session") == session
                                for e in second.book.events("acme")))
        finally:
            second.runner.close()
            second.server_close()


if __name__ == "__main__":
    unittest.main(verbosity=1)
