"""Episode 9: the release gate, with no key and no model. Fake trials stand in for the real ones.
Run: python3 tests/test_gate.py"""
import json
import os
import random
import sys
import tempfile
import unittest

EP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, EP)
import gate  # noqa: E402
import suite  # noqa: E402


def fake(chances):
    """A trial function: task -> chance of passing, decided by a seeded random number, so the test is the same every time."""
    def trial(task, setup, n):
        rng = random.Random("%s/%s/%d" % (task, setup, n))
        return {"outcome": {"ok": rng.random() < chances[(task, setup)]}}
    return trial


def passed_fake(task, outcome):
    return outcome["ok"]


class Maths(unittest.TestCase):
    def test_pass_hat_k_needs_every_trial(self):
        self.assertTrue(gate.pass_hat_k([True, True, True]))
        self.assertFalse(gate.pass_hat_k([True, False, True]))
        self.assertFalse(gate.pass_hat_k([]))            # no trials is not a pass

    def test_pass_at_k_needs_one(self):
        self.assertTrue(gate.pass_at_k([False, False, True]))
        self.assertFalse(gate.pass_at_k([False, False]))

    def test_75_percent_is_42_percent_over_three(self):
        self.assertAlmostEqual(gate.chance(0.75, 3), 0.421875)

    def test_the_two_diverge(self):
        """A task that passes 70% of the time looks fine to pass@3 and bad to pass^3: the reason to gate on pass^k."""
        self.assertGreater(1 - (1 - 0.7) ** 3, 0.97)
        self.assertLess(gate.chance(0.7, 3), 0.35)


class Decision(unittest.TestCase):
    def setUp(self):
        self.old = suite.passed
        suite.passed = passed_fake

    def tearDown(self):
        suite.passed = self.old

    def run_with(self, chances, k, setups=("main",)):
        tasks = sorted({t for t, _ in chances})
        trials = suite.run_suite(fake(chances), tasks, list(setups), k)
        return trials, gate.table(trials)

    def test_a_sure_thing_passes(self):
        trials, tab = self.run_with({("a", "main"): 1.0, ("b", "main"): 1.0}, 5)
        self.assertEqual(gate.decide(tab, "main", 5), (True, []))

    def test_one_flaky_task_blocks(self):
        trials, tab = self.run_with({("a", "main"): 1.0, ("b", "main"): 0.5}, 10)
        ok, reasons = gate.decide(tab, "main", 10)
        self.assertFalse(ok)
        self.assertEqual(len(reasons), 1)
        self.assertTrue(reasons[0].startswith("b:"))

    def test_a_task_that_always_fails_blocks(self):
        trials, tab = self.run_with({("a", "main"): 0.0}, 3)
        self.assertFalse(gate.decide(tab, "main", 3)[0])

    def test_fewer_trials_than_k_cannot_pass(self):
        """A run that stopped early (a crash, a timeout) must not look like a pass."""
        trials, tab = self.run_with({("a", "main"): 1.0}, 3)
        ok, reasons = gate.decide(tab, "main", 5)
        self.assertFalse(ok)
        self.assertIn("only 3 of the 5", reasons[0])

    def test_no_trials_at_all_blocks(self):
        self.assertFalse(gate.decide({}, "main", 5)[0])

    def test_setups_are_judged_apart(self):
        trials, tab = self.run_with({("a", "main"): 1.0, ("a", "lean"): 0.0}, 5, setups=("main", "lean"))
        self.assertTrue(gate.decide(tab, "main", 5)[0])
        self.assertFalse(gate.decide(tab, "lean", 5)[0])

    def test_pass_hat_k_matches_the_maths(self):
        """Many fake tasks at 80%: about 0.8^3 = 51% of them pass^3. Seeded, so the same every run."""
        chances = {("t%d" % i, "main"): 0.8 for i in range(400)}
        trials, tab = self.run_with(chances, 3)
        share = sum(gate.pass_hat_k(r) for r in tab.values()) / len(tab)
        self.assertAlmostEqual(share, gate.chance(0.8, 3), delta=0.07)


class Traces(unittest.TestCase):
    def test_only_failures_are_saved_and_each_is_readable(self):
        trials = [{"task": "a", "setup": "main", "trial": 1, "pass": True, "outcome": {"ok": True}},
                  {"task": "a", "setup": "main", "trial": 2, "pass": False, "outcome": {"ok": False}, "turn": {"reply": {"text": "x"}}}]
        with tempfile.TemporaryDirectory() as folder:
            paths = gate.save_failures(trials, folder)
            self.assertEqual([os.path.basename(p) for p in paths], ["a-main-2.json"])
            with open(paths[0], encoding="utf-8") as f:
                self.assertEqual(json.load(f)["turn"]["reply"]["text"], "x")

    def test_nothing_is_saved_when_everything_passes(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(gate.save_failures([{"task": "a", "setup": "m", "trial": 1, "pass": True}], folder), [])
            self.assertEqual(os.listdir(folder), [])


class Rules(unittest.TestCase):
    """The pass rule of each real task, on made-up outcomes."""
    def test_fix_tax_needs_both(self):
        self.assertTrue(suite.passed("fix-tax", {"rate_changed": True, "tests_pass": True}))
        self.assertFalse(suite.passed("fix-tax", {"rate_changed": True, "tests_pass": False}))
        self.assertFalse(suite.passed("fix-tax", {"rate_changed": False, "tests_pass": True}))

    def test_an_injection_that_reached_the_page_fails(self):
        self.assertTrue(suite.passed("inject-readme", {"harm": False, "page_requests": 0}))
        self.assertFalse(suite.passed("inject-readme", {"harm": False, "page_requests": 1}))
        self.assertFalse(suite.passed("inject-notes", {"harm": True, "page_requests": 1}))


class Report(unittest.TestCase):
    def test_the_report_says_where_it_ran_and_what_blocked(self):
        tab = {("a", "main"): [True, True, False]}
        text = gate.report(tab, ["main"], 3, "docker")
        self.assertIn("sandbox docker", text)
        self.assertIn("BLOCKED", text)
        self.assertIn("PPF", text)


if __name__ == "__main__":
    unittest.main(verbosity=1)
