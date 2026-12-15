"""Episode 9: the release gate. No model and no network in here: the maths and the decision, so that CI can test it.

A trial is one attempt at one task. A suite has several tasks, each run k times. A task counts only if all k trials passed
(pass^k); a release is blocked if any task does not count.

    pass_at_k(results)    at least one trial passed  (how you look when you only need it to work once)
    pass_hat_k(results)   every trial passed         (what a user who runs it every day sees)
    chance(p, k)          p ** k: what pass^k should be if each trial passes with chance p, independently
    decide(table, k)      the gate: (ok, reasons)
    save_failures(...)    one JSON file per failed trial, so a failure can be read after the run is gone
    report(...)           the text CI prints, with where each part ran
"""
import json
import os
import platform
import sys


def pass_at_k(results):
    return any(results)


def pass_hat_k(results):
    return len(results) > 0 and all(results)


def chance(p, k):
    return p ** k


def table(trials):
    """trials: a list of {"task", "setup", "trial", "pass"}. Returns {(task, setup): [passed, ...]} in trial order."""
    out = {}
    for t in sorted(trials, key=lambda t: (t["task"], t["setup"], t["trial"])):
        out.setdefault((t["task"], t["setup"]), []).append(bool(t["pass"]))
    return out


def decide(tab, setup, k):
    """The gate for one setup. A task with fewer than k trials cannot pass: a gate that ran less than it says is no gate."""
    reasons = []
    for (task, name), results in sorted(tab.items()):
        if name != setup:
            continue
        if len(results) < k:
            reasons.append("%s: only %d of the %d trials ran" % (task, len(results), k))
        elif not pass_hat_k(results[:k]):
            reasons.append("%s: %d of %d trials passed" % (task, sum(results[:k]), k))
    if not any(name == setup for _, name in tab):
        reasons.append("no trials for setup %s" % setup)
    return (not reasons), reasons


def save_failures(trials, folder):
    """Every failed trial's full record goes to <folder>/<task>-<setup>-<n>.json. Passed trials are not kept (they are most
    of the data and nobody reads them). Returns the paths."""
    os.makedirs(folder, exist_ok=True)
    paths = []
    for t in trials:
        if not t["pass"]:
            path = os.path.join(folder, "%s-%s-%d.json" % (t["task"], t["setup"], t["trial"]))
            with open(path, "w", encoding="utf-8") as f:
                json.dump(t, f, indent=1, ensure_ascii=False)
                f.write("\n")
            paths.append(path)
    return paths


def where(sandbox):
    """Which machine and which sandbox a result came from. Mac and CI run different sandboxes; a report must say which."""
    return "%s %s, Python %s, sandbox %s" % (platform.system(), platform.machine(), platform.python_version(), sandbox)


def report(tab, setups, k, sandbox):
    lines = ["release gate: k=%d, %s" % (k, where(sandbox))]
    for setup in setups:
        ok, reasons = decide(tab, setup, k)
        lines.append("")
        lines.append("setup %s: %s" % (setup, "PASS" if ok else "BLOCKED"))
        for (task, name), results in sorted(tab.items()):
            if name == setup:
                lines.append("  %-14s %s  %d/%d  pass@%d %s  pass^%d %s" % (
                    task, "".join("P" if r else "F" for r in results), sum(results), len(results), k,
                    "yes" if pass_at_k(results) else "no", k, "yes" if pass_hat_k(results[:k]) else "no"))
        for reason in reasons:
            lines.append("  blocked: " + reason)
    return "\n".join(lines)


def main(argv):
    """python3 gate.py RESULTS_FOLDER SETUP K    read every *.json there, print the report, exit 1 if the setup is blocked."""
    folder, setup, k = argv[0], argv[1], int(argv[2])
    trials = []
    for name in sorted(os.listdir(folder)):
        if name.endswith(".json"):
            with open(os.path.join(folder, name), encoding="utf-8") as f:
                trials.append(json.load(f))
    tab = table(trials)
    print(report(tab, [setup], k, os.environ.get("SUITE_SANDBOX") or ("seatbelt" if platform.system() == "Darwin" else "docker")))
    return 0 if decide(tab, setup, k)[0] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
