"""Episode 13: find strings that look like keys and passwords, and replace them. By shape only.

A pattern finds what a secret usually looks like (sk-..., AKIA..., a private key block, password = something). It cannot
find a secret that has no shape (a password in a sentence), and it can hit something that only looks like one. The test
corpus in tests/test_data.py counts both, and the article reports the numbers."""
import json
import os
import re
import tempfile

PATTERNS = (
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S)),
    ("api-key", re.compile(r"\bsk-[A-Za-z0-9][A-Za-z0-9_-]{15,}")),
    ("aws-key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}")),
    ("slack-token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")),
    ("bearer", re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/=-]{16,}")),
)
# NAME = value, NAME: value, "name": "value", for names that say they are secret. Keeps the name, replaces the value.
ASSIGN = re.compile(r"(?i)((?:password|passwd|pwd|secret|api[_-]?key|access[_-]?key|auth[_-]?token|token)[\"']?\s*[:=]\s*[\"']?)"
                    r"([^\s\"',;]{4,})")
MARK = "[REDACTED:%s]"


def redact(text):
    """Returns (new text, number of replacements)."""
    count = 0

    def sub(name):
        def f(m):
            nonlocal count
            count += 1
            return (m.group(1) if m.lastindex else "") + MARK % name
        return f

    for name, pattern in PATTERNS:
        text = pattern.sub(sub(name), text)
    def assign(m):
        nonlocal count
        if m.group(2).startswith("[REDACTED"):
            return m.group(0)
        count += 1
        return m.group(1) + MARK % "assignment"
    text = ASSIGN.sub(assign, text)
    return text, count


def _walk(value):
    """Redacts every string inside a parsed JSON value. Returns (new value, count)."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list):
        total, out = 0, []
        for item in value:
            new, n = _walk(item)
            out.append(new)
            total += n
        return out, total
    if isinstance(value, dict):
        total, out = 0, {}
        for key, item in value.items():
            new, n = _walk(item)
            out[key] = new
            total += n
        return out, total
    return value, 0


def redact_file(path):
    """Rewrites one saved conversation (a JSON file) with its secrets replaced. Same owner, same mode. Returns the number of
    replacements; a file with none is left alone, a file that is not JSON is left alone and counted as 0."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return 0
    new, count = _walk(data)
    if count == 0:
        return 0
    info = os.stat(path)
    fd, temp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".redact-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(new, f)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(temp, info.st_mode & 0o7777)
        try:
            os.chown(temp, info.st_uid, info.st_gid)
        except PermissionError:
            pass                                          # not root (a test on the Mac): the owner is already this user
        os.replace(temp, path)
    except BaseException:
        if os.path.exists(temp):
            os.remove(temp)
        raise
    return count
