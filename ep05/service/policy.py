"""May this tool call run? One function, decide(), used by the service for every call.

Three sources: the company policy (in the service's database, changed only by an admin), and a project and a user
file (in folders the agent can write, so only their deny and ask rules count).
Order: deny, then ask, then allow. No rule: ask. Anything the policy does not understand: deny.
Rule names: Read covers read_file and grep, Edit covers edit_file, Bash covers run_bash, Mcp covers the tools of an
approved tool server (Mcp(tickets__get_ticket), Mcp(tickets__*))."""
import json
import os
import re
import stat
import unicodedata
from collections import namedtuple

NAMES = {"read_file": "Read", "grep": "Read", "edit_file": "Edit", "run_bash": "Bash"}
EFFECTS = ("deny", "ask", "allow")
SPLIT = re.compile(r"&&|\|\||;|\||&|\n")
# a command holding one of these cannot be judged by its words, so no allow rule covers it
UNSAFE = ("$(", "`", "<(", ">(", ">")
MAX_FILES = 2000                    # a grep over more files than this is refused
MAX_RULE_FILE = 64 * 1024
# company_rules_only: allow rules from anyone else are ignored. disable_bypass: no session may skip the asking.
# plain_commands_only: an allow rule covers a command only if every word in it means what it says (see not_plain).
LOCKS = ("company_rules_only", "disable_bypass", "plain_commands_only")
# no quotes, no $, no *, ?, [ ], { }, ~ or \\ : the shell would turn those into words the rules never saw
PLAIN = re.compile(r"[A-Za-z0-9_ ./:=,@+%-]+")
SERVER_NAME = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")

Rule = namedtuple("Rule", "effect kind spec source")
Verdict = namedtuple("Verdict", "effect rule reason")


class PolicyError(Exception):
    pass


def parse_rules(body, source):
    """body: {"deny": [...], "ask": [...], "allow": [...]}. A rule that cannot be understood is an error."""
    if not isinstance(body, dict):
        raise PolicyError("rules must be an object")
    rules = []
    for effect in EFFECTS:
        entries = body.get(effect, [])
        if not isinstance(entries, list):
            raise PolicyError("%s must be a list" % effect)
        for text in entries:
            m = re.fullmatch(r"(Read|Edit|Bash|Mcp)\((.+)\)", text, re.S) if isinstance(text, str) else None
            if not m:
                raise PolicyError("not a rule: %r (use Read(...), Edit(...), Bash(...) or Mcp(...))" % (text,))
            rules.append(Rule(effect, m.group(1), m.group(2), source))
    return rules


def parse_company(body):
    """body: {"rules": {...}, "locks": {...}}. Returns (rules, locks). Anything unknown is an error."""
    if not isinstance(body, dict) or set(body) - {"rules", "locks", "tool_servers", "sandbox"}:
        raise PolicyError('a policy is {"rules": {...}, "locks": {...}, "tool_servers": {...}, "sandbox": {...}}')
    tool_servers(body)
    sandbox_settings(body)
    rules, locks = body.get("rules", {}), body.get("locks", {})
    if not isinstance(rules, dict) or set(rules) - set(EFFECTS):
        raise PolicyError("rules are deny, ask and allow")
    if not isinstance(locks, dict) or set(locks) - set(LOCKS) or not all(type(v) is bool for v in locks.values()):
        raise PolicyError("locks are %s, each true or false" % " and ".join(LOCKS))
    return parse_rules(rules, "company"), locks


def tool_servers(body):
    """The tool servers the company approved: {name: {"command": [program, argument, ...], "pin": fingerprint}}.
    Only the company policy can name one. The pin is the fingerprint of the tool list an admin read and accepted."""
    servers = body.get("tool_servers", {})
    if not isinstance(servers, dict):
        raise PolicyError("tool_servers must be an object")
    for name, server in servers.items():
        command = server.get("command") if isinstance(server, dict) else None
        if (not SERVER_NAME.fullmatch(name) or set(server) != {"command", "pin"} or not isinstance(server["pin"], str)
                or not isinstance(command, list) or not command or not all(isinstance(w, str) for w in command)):
            raise PolicyError('a tool server is "name": {"command": ["program", "argument"], "pin": "..."}')
    return servers


def sandbox_settings(body):
    """{"auto_allow": true}: a command no rule names runs without asking, because the sandbox holds it. A deny still wins."""
    settings = body.get("sandbox", {})
    if not isinstance(settings, dict) or set(settings) - {"auto_allow"} or not all(
            type(v) is bool for v in settings.values()):
        raise PolicyError('sandbox is {"auto_allow": true or false}')
    return settings


def not_plain(command, root):
    """Why an allow rule must not cover this command, or None. A rule judges words. The shell and the program may
    read them differently, so only words that mean what they say are accepted:
    no character the shell rewrites, no "..", no path or link that leads out of the project."""
    for part in (p.strip() for p in SPLIT.split(command) if p.strip()):
        if not PLAIN.fullmatch(part):
            return "it holds a character the shell may rewrite"
        for word in part.split():
            if ".." in word:
                return 'it holds ".."'
            if word.startswith("-") and "/" in word:
                return "a path is glued to an option"
            for piece in word.split("="):
                full = os.path.join(root, piece)        # a piece that starts with / replaces the root
                if (piece.startswith("/") or os.path.lexists(full)) and not _inside(os.path.realpath(full), root):
                    return "it names a path or a link that leads outside the project"
    return None


def file_rules(path, root, source):
    """Rules from a file in a folder the agent can write: only deny and ask count, never allow.
    A missing file is fine. A file that cannot be read safely is an error, and the caller denies everything."""
    if not os.path.lexists(path):
        return []
    real = os.path.realpath(path)
    if real != os.path.join(os.path.realpath(root), os.path.relpath(path, root)):
        raise PolicyError("%s rule file is a link" % source)
    info = os.stat(real)
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_RULE_FILE:
        raise PolicyError("%s rule file is not a small plain file" % source)
    try:
        with open(real, encoding="utf-8") as f:
            rules = parse_rules(json.load(f), source)
    except (OSError, ValueError, RecursionError):
        raise PolicyError("%s rule file cannot be read" % source)     # never quote its content
    return [r for r in rules if r.effect != "allow"]


def _plain(text):
    return unicodedata.normalize("NFC", text)


def matches(rule, text):
    """* matches any text. A trailing " *" also matches the bare command. deny and ask ignore upper and lower case,
    because the Mac's file system does: Read(secret.txt) must also stop SECRET.TXT. allow does not."""
    def esc(part):
        return ".*".join(re.escape(x) for x in part.split("*"))
    spec = _plain(rule.spec)
    regex = esc(spec[:-2]) + "(?: .*)?" if spec.endswith(" *") else esc(spec)
    flags = re.S if rule.effect == "allow" else re.S | re.I
    return re.fullmatch(regex, _plain(text), flags) is not None


def _inside(path, root):
    return path == root or path.startswith(root + os.sep)


def _subjects(tool, args, root):
    """Returns (parts, whole). Every part must be allowed; a deny or ask on any part or on the whole counts."""
    if tool.startswith("mcp__"):                     # the subject is server__tool; the arguments are not judged
        return [tool[len("mcp__"):]], []
    if tool == "run_bash":
        command = args.get("command")
        if not isinstance(command, str) or not command.strip():
            raise PolicyError("no command")
        parts = [p.strip() for p in SPLIT.split(command) if p.strip()]
        return parts or [command], [command.strip()]
    path = args.get("path", "." if tool == "grep" else None)
    if not isinstance(path, str) or "\0" in path:
        raise PolicyError("no path")
    full = os.path.realpath(os.path.join(root, path))
    if not _inside(full, root):
        raise PolicyError("the path is outside the project")
    if tool != "grep" or not os.path.isdir(full):
        return [os.path.relpath(full, root)], []
    # grep shows lines of every file under the folder, so every one of those files is a subject
    parts, names = [], []
    for folder, _, files in os.walk(full):
        for name in files:
            shown = os.path.join(folder, name)
            target = os.path.realpath(shown)
            if not _inside(target, root):
                raise PolicyError("the folder holds a link that leads outside the project: %s"
                                  % os.path.relpath(shown, root))
            parts.append(os.path.relpath(target, root))
            names.append(os.path.relpath(shown, root))
            if len(parts) > MAX_FILES:
                raise PolicyError("too many files; search a smaller folder")
    return parts or [os.path.relpath(full, root)], names + [os.path.relpath(full, root)]


def decide(company, others, locks, tool, args, root):
    """company, others: lists of Rule. root: the project folder, already a real path."""
    kind = "Mcp" if tool.startswith("mcp__") else NAMES.get(tool)
    if kind is None:
        return Verdict("deny", None, "the policy has no rule name for the tool %s" % tool)
    try:
        parts, whole = _subjects(tool, args, root)
    except PolicyError as e:
        return Verdict("deny", None, str(e))
    if locks.get("company_rules_only"):
        others = [r for r in others if r.effect != "allow"]      # their deny and ask still count
    rules = [r for r in list(company) + list(others) if r.kind == kind]
    for effect in ("deny", "ask"):
        for rule in rules:
            if rule.effect == effect:
                for text in parts + whole:
                    if matches(rule, text):
                        return Verdict(effect, label(rule), "%s matches %s" % (label(rule), text))
    if kind == "Bash" and any(mark in args["command"] for mark in UNSAFE):
        return Verdict("ask", None, "this command writes a file or builds another command")
    if kind == "Bash" and locks.get("plain_commands_only"):
        why = not_plain(args["command"], root)
        if why:
            return Verdict("ask", None, "not a plain command: %s" % why)
    used = []
    for text in parts:
        hit = next((r for r in rules if r.effect == "allow" and matches(r, text)), None)
        if hit is None:
            return Verdict("ask", None, "no rule allows %s" % text)
        used.append(hit)
    return Verdict("allow", label(used[0]), "allowed by rule")


def label(rule):
    return "%s: %s(%s)" % (rule.source, rule.kind, rule.spec)
