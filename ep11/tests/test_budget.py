"""Episode 8: a cost ceiling. The proxy prices every model call, holds the worst case before sending it, and refuses
the call that would cross a user's daily cap. No real key, no real model, a fake clock for the day boundary.
Run: python3 tests/test_budget.py"""
import json
import os
import tempfile
import threading
import unittest
from unittest import mock

import stack
from fakes import FakeClock
from stack import KEY, Stack, script
from test_keyproxy import GOOD, post

import keyproxy
import pricing
from store import Store

TABLE = {"models": {"stub": {"input": 1.0, "cache_hit": 0.1, "output": 2.0}},
         "unknown_model": {"input": 9.0, "cache_hit": 9.0, "output": 9.0}}
USER = "lin@acme"


class Prices(unittest.TestCase):
    def test_cost_from_usage(self):
        p = pricing.Prices(TABLE)
        self.assertEqual(p.actual("stub", {"input_tokens": 1000, "output_tokens": 500, "cache_read_input_tokens": 2000}),
                         1000 + 200 + 1000)

    def test_bad_usage_is_not_a_price(self):
        p = pricing.Prices(TABLE)
        for usage in (None, {}, {"input_tokens": "x", "output_tokens": 1}, {"input_tokens": -1, "output_tokens": 1}):
            self.assertIsNone(p.actual("stub", usage))

    def test_an_unknown_model_is_priced_high(self):
        p = pricing.Prices(TABLE)
        self.assertGreater(p.reserve("other", 300, 100), p.reserve("stub", 300, 100))

    def test_the_real_price_file_has_the_pinned_model(self):
        table = pricing.load()
        self.assertIn("deepseek-flash", table["models"])
        self.assertTrue(table["checked"])


class Proxy(unittest.TestCase):
    """The proxy with a budget, in front of a model on the loopback."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.store = Store(os.path.join(self.dir.name, "data", "agentd.db"))
        self.store.add_user(USER, "acme", "user", "x")
        self.clock = FakeClock(1_800_000_000)           # a fixed day
        self.upstream = stack.model(script())
        self.url = "http://127.0.0.1:%d" % self.upstream.server_address[1]
        self.proxy = keyproxy.KeyProxy(KEY, self.url, "stub", clock=self.clock)
        self.proxy.budget = keyproxy.Budget(self.store, pricing.Prices(TABLE), self.clock)
        self.token = self.proxy.tokens.issue(USER, "s-1.json", seconds=10 ** 6, calls=10 ** 6)
        self.hold = self.proxy.budget.prices.reserve("stub", len(json.dumps(GOOD)), GOOD["max_tokens"])

    def tearDown(self):
        for server in (self.proxy, self.upstream):
            server.shutdown()
            server.server_close()
        self.dir.cleanup()

    def day(self):
        return self.proxy.budget.day()

    def spent(self):
        return self.store.spend(USER, self.day())

    def test_no_cap_no_calls(self):
        status, answer = post(self.proxy, self.token, GOOD)
        self.assertEqual(status, 429)
        self.assertIn("no daily budget", answer["error"]["message"])
        self.assertEqual(self.upstream.seen, [])

    def test_calls_are_paid_for_and_the_cap_stops_the_next_one(self):
        self.store.set_cap(USER, self.hold * 3)           # room for three holds
        self.upstream.usage = lambda body: {"input_tokens": 10, "output_tokens": 5}
        statuses = [post(self.proxy, self.token, GOOD)[0] for _ in range(40)]
        sent = statuses.count(200)
        self.assertGreater(sent, 3)                        # real cost is far under the worst case
        self.assertEqual(statuses[-1], 429)
        self.assertEqual(len(self.upstream.seen), sent)    # a refused call never reached the model
        row = self.spent()
        self.assertEqual(row["spent_micro"], 20 * sent)
        self.assertLessEqual(row["spent_micro"], self.hold * 3)
        self.assertEqual(row["reserved_micro"], 0)         # no hold left over

    def test_the_refusal_says_what_to_do_and_the_sdk_is_told_not_to_retry(self):
        self.store.set_cap(USER, 1)
        import urllib.request
        request = urllib.request.Request(self.proxy.url + "/v1/messages", json.dumps(GOOD).encode(),
                                         {"content-type": "application/json", "x-api-key": self.token})
        try:
            stack.DIRECT.open(request, timeout=10)
            self.fail("should be refused")
        except Exception as e:
            self.assertEqual(e.code, 429)
            self.assertEqual(e.headers["x-should-retry"], "false")
            message = json.loads(e.read())["error"]
            self.assertEqual(message["type"], "budget_exceeded")
            self.assertIn("Ask your admin", message["message"])

    def test_the_overshoot_is_at_most_one_call(self):
        """The estimate of the input can be too low. Then one call costs more than its hold, once."""
        cap = self.hold * 2
        self.store.set_cap(USER, cap)
        big = self.hold * 5                                # the real cost of every call: five times the hold
        self.upstream.usage = lambda body: {"input_tokens": big, "output_tokens": 0}
        statuses = [post(self.proxy, self.token, GOOD)[0] for _ in range(10)]
        self.assertEqual(statuses.count(200), 1)           # the first call fits its hold, then the cap is passed
        over = self.spent()["spent_micro"] - cap
        self.assertGreater(over, 0)
        self.assertLess(over, big)                         # less than one call's real cost

    def test_no_usage_in_the_answer_counts_the_worst_case_and_says_so(self):
        self.store.set_cap(USER, self.hold * 10)
        self.upstream.usage = lambda body: None
        self.assertEqual(post(self.proxy, self.token, GOOD)[0], 200)
        row = self.spent()
        self.assertEqual((row["spent_micro"], row["estimated_calls"]), (self.hold, 1))

    def test_a_provider_error_costs_nothing(self):
        self.store.set_cap(USER, self.hold * 10)
        self.upstream.status = 500
        post(self.proxy, self.token, GOOD)
        row = self.spent()
        self.assertEqual((row["spent_micro"], row["reserved_micro"]), (0, 0))

    def test_no_answer_at_all_counts_the_worst_case(self):
        self.store.set_cap(USER, self.hold * 10)
        self.proxy.upstream = "http://127.0.0.1:1"        # nothing listens there
        self.assertEqual(post(self.proxy, self.token, GOOD)[0], 504)
        row = self.spent()
        self.assertEqual((row["spent_micro"], row["estimated_calls"]), (self.hold, 1))

    def test_when_the_store_fails_nothing_is_sent(self):
        self.store.set_cap(USER, self.hold * 10)
        with mock.patch.object(Store, "reserve", side_effect=OSError("disk")):
            status, answer = post(self.proxy, self.token, GOOD)
        self.assertEqual(status, 503)
        self.assertEqual(self.upstream.seen, [])

    def test_a_call_that_cannot_be_recorded_gives_its_hold_back(self):
        self.store.set_cap(USER, self.hold * 10)
        self.proxy.record = mock.Mock(side_effect=OSError("full"))
        self.assertEqual(post(self.proxy, self.token, GOOD)[0], 503)
        self.assertEqual(self.upstream.seen, [])
        self.assertEqual(self.spent()["reserved_micro"], 0)

    def test_parallel_calls_cannot_both_slip_under_the_cap(self):
        self.store.set_cap(USER, self.hold * 3)
        self.upstream.usage = lambda body: {"input_tokens": self.hold, "output_tokens": 0}     # each costs one hold
        results = []
        threads = [threading.Thread(target=lambda: results.append(post(self.proxy, self.token, GOOD)[0]))
                   for _ in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(results.count(200), 3)
        self.assertEqual(results.count(429), 9)

    def test_the_next_day_starts_empty(self):
        self.store.set_cap(USER, self.hold * 2)
        self.upstream.usage = lambda body: {"input_tokens": self.hold, "output_tokens": 0}
        while post(self.proxy, self.token, GOOD)[0] == 200:
            pass
        self.assertEqual(post(self.proxy, self.token, GOOD)[0], 429)
        self.clock.advance(24 * 3600)
        self.assertEqual(post(self.proxy, self.token, GOOD)[0], 200)

    def test_a_cap_is_per_user(self):
        self.store.add_user("sam@acme", "acme", "user", "y")
        self.store.set_cap(USER, 1)
        self.store.set_cap("sam@acme", self.hold * 10)
        other = self.proxy.tokens.issue("sam@acme", "s-2.json", seconds=10 ** 6, calls=100)
        self.assertEqual(post(self.proxy, self.token, GOOD)[0], 429)
        self.assertEqual(post(self.proxy, other, GOOD)[0], 200)


class Service(unittest.TestCase):
    """Through the whole service: admin sets caps, a user hits one, the engine sees the words."""

    def setUp(self):
        self.s = Stack(answer=script(stack.call("list_files", path=".")))

    def tearDown(self):
        self.s.close()

    def test_only_an_admin_sets_or_reads_budgets(self):
        self.assertEqual(self.s.http("PUT", "/budgets/lin@acme", {"daily_cap_usd": 5}, "lin")[0], 403)
        self.assertEqual(self.s.http("GET", "/members", None, "lin")[0], 403)

    def test_an_admin_sets_a_cap_and_sees_the_spend(self):
        self.assertEqual(self.s.http("PUT", "/budgets/lin@acme", {"daily_cap_usd": 5}, "root")[0], 200)
        session = self.s.session("lin")
        self.s.say(session, "go", "lin")
        status, reply = self.s.http("GET", "/members", None, "root")
        lin = [m for m in reply["members"] if m["user"] == "lin@acme"][0]
        self.assertEqual(lin["daily_cap_usd"], 5)
        self.assertGreater(lin["spent_usd"], 0)
        self.assertGreaterEqual(lin["calls"], 2)

    def test_bad_caps_and_other_tenants_are_refused(self):
        for body in ({}, {"daily_cap_usd": -1}, {"daily_cap_usd": "5"}, {"daily_cap_usd": 10 ** 9}):
            self.assertEqual(self.s.http("PUT", "/budgets/lin@acme", body, "root")[0], 400)
        self.assertEqual(self.s.http("PUT", "/budgets/lin@other", {"daily_cap_usd": 1}, "root")[0], 404)
        stack.auth.create_user(self.s.service.store, "kai@beta", "user")
        self.assertEqual(self.s.http("PUT", "/budgets/kai@beta", {"daily_cap_usd": 1}, "root")[0], 404)
        self.assertIsNone(self.s.service.store.cap("kai@beta"))

    def test_a_user_over_the_cap_gets_a_clear_message_and_the_log_shows_it(self):
        self.s.http("PUT", "/budgets/lin@acme", {"daily_cap_usd": 0.000001}, "root")
        session = self.s.session("lin")
        status, reply = self.s.http("POST", "/sessions/%s/messages" % session, {"text": "go"}, "lin")
        self.assertEqual(status, 502)
        self.assertIn("budget", reply["message"].lower())
        self.assertEqual(self.s.model.seen, [])
        status, log = self.s.http("GET", "/audit", {}, "root")
        self.assertTrue([e for e in log["events"] if e["type"] == "budget_refused" and e["source"] == "proxy"])

    def test_a_user_with_no_cap_cannot_call_the_model(self):
        self.s.service.store._db().execute("DELETE FROM budgets WHERE user_id='lin@acme'")
        session = self.s.session("lin")
        status, reply = self.s.http("POST", "/sessions/%s/messages" % session, {"text": "go"}, "lin")
        self.assertEqual(status, 502)
        self.assertEqual(self.s.model.seen, [])

    def test_the_budget_change_is_in_the_audit_log(self):
        self.s.http("PUT", "/budgets/sam@acme", {"daily_cap_usd": 2}, "root")
        status, log = self.s.http("GET", "/audit", {}, "root")
        self.assertTrue([e for e in log["events"] if e["type"] == "budget_set" and e["target"] == "sam@acme"])


if __name__ == "__main__":
    unittest.main(verbosity=1)
