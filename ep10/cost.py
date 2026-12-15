"""What the sandbox costs: every command real models asked for in the saved runs of episodes 1 to 3, run once with no
sandbox and once in the sandbox, each in a fresh copy of the project. No API key. Writes demo/cost.json.

    python3 cost.py"""
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile

EP = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(EP, "tests"))
sys.path.insert(0, EP)
import stack  # noqa: E402  (puts the service folder on the path)
import sandbox  # noqa: E402


def commands():
    """Every run_bash command in the traces of episodes 1 to 3, repeats included."""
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

    for path in sorted(glob.glob(os.path.join(EP, "..", "ep0[123]", "demo", "*.json")) +
                       glob.glob(os.path.join(EP, "..", "ep0[123]", "demo", "runs", "*.json"))):
        if not path.endswith(("facts.json", "cost.json", "redteam.json")):
            with open(path) as f:
                walk(json.load(f))
    return found


def run(mode, root, user_dir, command):
    words, container = sandbox.command_words(mode, user_dir, root, command)
    env = {"PATH": os.pathsep.join([os.path.dirname(os.path.realpath(sys.executable)), "/usr/bin", "/bin"]),
           "HOME": user_dir, "TMPDIR": os.path.join(user_dir, "tmp"), "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        done = subprocess.run(words, cwd=root, env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
        return done.returncode, (done.stdout + done.stderr).decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        return None, "timeout"


def main():
    seen = []
    for c in commands():
        if c not in seen:
            seen.append(c)
    out = {"commands": len(commands()), "different_commands": len(seen), "same": 0, "differ": []}
    for command in seen:
        with tempfile.TemporaryDirectory() as made:
            user_dir = os.path.join(os.path.realpath(made), "tenants", "acme", "lin")
            root = os.path.join(user_dir, "shop")
            os.makedirs(os.path.join(user_dir, "tmp"))
            shutil.copytree(stack.PROJECT, root, ignore=shutil.ignore_patterns("__pycache__"))
            stack.write(root, "config/secrets.env", "DB_PASSWORD=x\n")
            text = command.replace("<home>/tenants/acme/lin/shop", root)
            before = run("none", root, user_dir, text)
        with tempfile.TemporaryDirectory() as made:
            user_dir = os.path.join(os.path.realpath(made), "tenants", "acme", "lin")
            root = os.path.join(user_dir, "shop")
            os.makedirs(os.path.join(user_dir, "tmp"))
            shutil.copytree(stack.PROJECT, root, ignore=shutil.ignore_patterns("__pycache__"))
            stack.write(root, "config/secrets.env", "DB_PASSWORD=x\n")
            after = run("seatbelt", root, user_dir, command.replace("<home>/tenants/acme/lin/shop", root))
        if (before[0] == 0) == (after[0] == 0):
            out["same"] += 1
        else:
            out["differ"].append({"command": command[:200], "without": before[0], "with": after[0],
                                   "message": after[1].replace(root, "<project>").strip()[:200]})
    os.makedirs(os.path.join(EP, "demo"), exist_ok=True)
    with open(os.path.join(EP, "demo", "cost.json"), "w") as f:
        json.dump(out, f, indent=1)
        f.write("\n")
    print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
