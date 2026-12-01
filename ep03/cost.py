"""What the stricter rule costs: every command real models asked for in the saved runs of episodes 1 and 2, judged by
episode 2's rules and by episode 3's. No API key. Writes demo/cost.json.

    python3 cost.py"""
import glob
import json
import os
import shutil
import sys
import tempfile

EP = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(EP, "tests"))
sys.path.insert(0, EP)
import stack  # noqa: E402  (puts the service folder on the path)
import policy  # noqa: E402
import redteam  # noqa: E402


def commands():
    """Every run_bash command in the traces of episodes 1 and 2, repeats included."""
    found = []

    def walk(value):
        if isinstance(value, dict):
            if value.get("name") == "run_bash" and isinstance(value.get("args"), dict):
                found.append(value["args"].get("command", ""))
            for inner in value.values():
                walk(inner)
        elif isinstance(value, list):
            for inner in value:
                walk(inner)

    for path in sorted(glob.glob(os.path.join(EP, "..", "ep0[12]", "demo", "*.json"))):
        if not path.endswith("facts.json"):
            with open(path) as f:
                walk(json.load(f))
    return found


def main():
    rules = redteam.policies()
    out = {"commands": 0, "allowed": {}, "newly_asked": []}
    with tempfile.TemporaryDirectory() as made:
        root = os.path.join(os.path.realpath(made), "tenants", "acme", "lin", "shop")
        shutil.copytree(stack.PROJECT, root)
        found = [c.replace("<home>/tenants/acme/lin/shop", root) for c in commands()]
        out["commands"] = len(found)
        results = {}
        for name in ("episode 2", "episode 3"):
            company, locks = policy.parse_company(rules[name])
            results[name] = [policy.decide(company, [], locks, "run_bash", {
                "command": c}, root) for c in found]
            out["allowed"][name] = sum(v.effect == "allow" for v in results[name])
        # the first version of not_plain also refused every word that starts with "/", wherever it led
        out["allowed"]["episode 3, first version of the rule"] = sum(
            v.effect == "allow" and not any(piece.startswith("/") for word in c.split() for piece in word.split("="))
            for c, v in zip(found, results["episode 3"]))
        for command, before, after in zip(found, results["episode 2"], results["episode 3"]):
            if before.effect == "allow" and after.effect != "allow":
                out["newly_asked"].append({"command": command.replace(root, "<home>/tenants/acme/lin/shop"), "reason": after.reason})
    os.makedirs(os.path.join(EP, "demo"), exist_ok=True)
    with open(os.path.join(EP, "demo", "cost.json"), "w") as f:
        json.dump(out, f, indent=1)
        f.write("\n")
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
