"""The two walls of episode 4. A rule judges the words of a command; a sandbox judges what the running process may touch.

    seatbelt   macOS sandbox-exec with the profiles in ../sandbox/. One around every command, one around the engine.
    docker     a throw-away container for every command (no network, read-only, no capabilities). Commands only.
    none       no sandbox. For tests that need to show what happens without one."""
import os
import re
import shutil
import subprocess
import sys
import uuid

SANDBOX_EXEC = "/usr/bin/sandbox-exec"
PROFILES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "sandbox")
DOCKER = shutil.which("docker") or "docker"      # an absolute path: commands run with a short PATH
DOCKER_IMAGE = os.environ.get("AGENTD_DOCKER_IMAGE", "python:3.12-slim")
MODES = ("seatbelt", "docker", "none")
TOOLS = os.environ.get("AGENTD_TOOLS") or os.path.join(os.path.dirname(PROFILES), "tools")   # where tool server programs may live


def tenant_uid(user_dir):
    """The Linux user of a person: the owner of their folder, tenants/<tenant>/<name>. None when AGENTD_RUN_AS is not set (the Mac)."""
    base = os.environ.get("AGENTD_RUN_AS")
    if not base:
        return None
    uid = os.stat(os.path.realpath(user_dir)).st_uid
    if uid <= int(base):
        raise PermissionError("this person has no Linux user of their own (its folder is owned by %d)" % uid)
    return uid


def run_as(user_dir):
    """Episode 12: Popen arguments that start a child as another user. In a container there is no Seatbelt, so the wall
    between the service (key, database, audit log) and the engine or a command is the Linux user. AGENTD_RUN_AS=20000
    turns it on; the user is the owner of the person's folder (made by provision.py), so two people are two users and
    neither can open the other's folder, in the same company or in another. A folder owned by root or by a user at or below the base is refused: a child must
    never run as the service. The service keeps root with a few capabilities; the child starts with none."""
    uid = tenant_uid(user_dir)
    return {} if uid is None else {"user": uid, "group": uid, "extra_groups": [], "umask": 0o077}


def make_folder(user_dir, name):
    """A folder the service makes inside a user's folder and the engine must write to (episode 12)."""
    path = os.path.join(user_dir, name)
    uid = tenant_uid(user_dir)
    os.makedirs(path, mode=0o700, exist_ok=True)
    if uid is not None:
        os.chown(path, uid, uid)
    return path


def default_mode():
    return os.environ.get("AGENTD_SANDBOX") or ("seatbelt" if sys.platform == "darwin" else "docker")


def glob_regex(base, spec):
    """A rule's path (`*` means any text, as in the rules) as a Seatbelt regular expression under the project folder."""
    return "^" + re.escape(base + "/") + ".*".join(re.escape(x) for x in spec.split("*")) + "$"


def denied(rules, project):
    """The Read and Edit deny rules of the company policy, as paths the sandbox must refuse as well. The same rule then
    holds for the file tool (the service says no) and for any program a command starts (the system says no).
    Returns (no_read, no_write): lists of (rule path, regular expression)."""
    base = os.path.realpath(project)
    no_read = [(r.spec, glob_regex(base, r.spec)) for r in rules if r.effect == "deny" and r.kind == "Read"]
    no_write = [(r.spec, glob_regex(base, r.spec)) for r in rules if r.effect == "deny" and r.kind == "Edit"]
    return no_read, no_write


def seatbelt_profile(profile, no_read=(), no_write=()):
    """The profile file plus one deny line per refused path. These come last, so they win over the broad allows."""
    with open(os.path.join(PROFILES, profile), encoding="utf-8") as f:
        text = f.read()
    for _, regex in no_read:
        text += '\n(deny file-read* (regex #"%s"))' % regex
    for _, regex in no_write:
        text += '\n(deny file-write* (regex #"%s"))' % regex
    return text


def seatbelt(profile, no_read=(), no_write=(), **params):
    """The words to put in front of a program. A profile starts from 'deny default' and then allows a short list."""
    words = [SANDBOX_EXEC]
    for key, value in params.items():
        if value.startswith("/"):
            value = os.path.realpath(value)             # the profile compares real paths, not links like /var -> /private/var
        words += ["-D", "%s=%s" % (key, value)]
    return words + ["-p", seatbelt_profile(profile, no_read, no_write)]


def model_address(url):
    """What the engine may connect to. Until the key proxy (episode 5) the engine talks to the model itself, so a real
    https address means 'any host, port 443'. A local test model is one exact address."""
    rest = url.split("://", 1)[-1].split("/", 1)[0]
    if rest.split(":")[0] in ("127.0.0.1", "localhost"):
        return "localhost:" + (rest.split(":")[1] if ":" in rest else "80")
    return "*:" + (rest.split(":")[1] if ":" in rest else "443")


def hidden_files(project, no_read):
    """Docker has no path rules. A file that must not be read is covered with an empty one; a folder that must not be
    written is mounted read-only. Only what exists when the command starts."""
    files, folders = [], []
    base = os.path.realpath(project)
    for folder, names, found in os.walk(base):
        for name in found:
            path = os.path.join(folder, name)
            if any(re.fullmatch(regex, path) for _, regex in no_read):
                files.append(path)
    return files, folders


def command_words(mode, user_dir, project, command, name=None, no_read=(), no_write=()):
    """The program and arguments that run one approved command. Returns (words, container name or None)."""
    if mode == "none":
        return ["/bin/sh", "-c", command], None
    if mode == "seatbelt":
        return seatbelt("command.sb", no_read, no_write, TENANT=user_dir) + ["/bin/sh", "-c", command], None
    if mode == "docker":
        name = name or "agentd-" + uuid.uuid4().hex[:12]
        covered, locked = [], []
        for path in hidden_files(project, no_read)[0]:
            covered += ["-v", "/dev/null:%s:ro" % path]
        base = os.path.realpath(project)
        for _, regex in no_write:                  # only a rule that names one folder, like .agent/*, can be mounted
            folder = regex[1:].replace("\\", "").rsplit("/.*$", 1)[0] if regex.endswith("/.*$") else None
            if folder and os.path.isdir(folder) and folder.startswith(base):
                locked += ["-v", "%s:%s:ro" % (folder, folder)]
        # The user's folder is mounted at the same path, so every path in a command means the same thing in both worlds.
        return [DOCKER, "run", "--rm", "--name", name, "--network", "none", "--read-only", "--cap-drop", "ALL",
                "--security-opt", "no-new-privileges", "--pids-limit", "128", "--memory", "256m",
                "--user", "%d:%d" % (os.getuid(), os.getgid()), "--tmpfs", "/tmp",
                "-e", "HOME=" + user_dir, "-e", "PYTHONDONTWRITEBYTECODE=1",
                "-v", "%s:%s" % (user_dir, user_dir)] + locked + covered + [
                "-w", project, DOCKER_IMAGE, "/bin/sh", "-c", command], name
    raise ValueError("unknown sandbox %r (one of %s)" % (mode, ", ".join(MODES)))


def stop_container(name):
    """Killing the docker client does not stop the container; this does."""
    if name:
        subprocess.run([DOCKER, "kill", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15)


def engine_words(mode, engine, deps, user_dir, model_url):
    """What goes in front of the engine process. Docker is only for commands here, so the engine is not wrapped."""
    if mode != "seatbelt":
        return []
    return seatbelt("engine.sb", ENGINE=engine, DEPS=deps, TENANT=user_dir, MODEL=model_address(model_url))


def tool_server_words(mode, user_dir, command):
    """What starts one tool server. Episode 6: it runs in its own sandbox, because its command comes from a tenant's
    policy. Docker mode only wraps commands, so there a tool server is refused rather than started without a wall."""
    if mode == "none":
        return list(command)
    if mode == "seatbelt":
        return seatbelt("toolserver.sb", TENANT=user_dir, TOOLS=TOOLS) + list(command)
    raise ValueError("tool servers run only under the seatbelt sandbox (docker mode has none for them yet)")
