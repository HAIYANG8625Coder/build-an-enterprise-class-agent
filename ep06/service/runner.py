"""Starts one engine for one message, answers every tool request from the policy, and runs the commands it allowed.
Everything the engine sends is treated as untrusted.

Episode 5: the engine never holds the model key. It gets a session token and the address of the key proxy
(service/keyproxy.py), which holds the key.

Episode 4: an allowed command runs inside a sandbox (service/sandbox.py), and the engine process itself runs inside
another one. The rules decide whether something may start; the sandbox decides what it can touch once it runs."""
import importlib.util
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading

import keyproxy
import policy
import sandbox
import tenant as tenants
from toolservers import ToolServers

ENGINE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "engine")
TURN_SECONDS = 600
COMMAND_SECONDS = 20
MAX_LINE = 1_000_000
MAX_REQUESTS = 200
MAX_OUTPUT = 4000


class Broken(Exception):
    """The engine sent something it never should."""


def sdk_folder():
    return os.path.dirname(os.path.dirname(importlib.util.find_spec("anthropic").origin))


def kill(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


class PolicyRunner:
    def __init__(self, model, model_url, model_key, store=None, sandbox_mode=None):
        """model_url and model_key are the provider's. Only the key proxy gets the key; the engine gets the proxy's
        address and a session token for one message."""
        self.model, self.model_url, self.store = model, model_url, store
        self.proxy = keyproxy.KeyProxy(model_key, model_url, model)
        self.sandbox_mode = sandbox_mode or sandbox.default_mode()

    def close(self):
        self.proxy.shutdown()
        self.proxy.server_close()

    def environment(self, user_dir, token):
        """Built from nothing. The engine's "model key" is a session token that only the proxy accepts."""
        where = tenants.layout(user_dir)
        return {"PATH": "/usr/bin:/bin", "HOME": user_dir, "TMPDIR": where["tmp"],
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONPATH": os.pathsep.join([ENGINE, sdk_folder()]),
                "AGENT_HOME": where["agent"], "AGENT_MEMORY": where["memory"],
                "MODEL_URL": self.proxy.url, "MODEL_KEY": token}

    # ------------------------------------------------------------ the decision
    def decide(self, job, tool, args, servers=None):
        """The company policy is read again for every call, so a new version applies to the very next one."""
        try:
            row = self.store.policy(job["tenant"])
            if row is None:                         # also for a session that skips asking: there is nothing to skip to
                raise policy.PolicyError("your company has published no policy")
            body = json.loads(row["body"])
            company, locks = policy.parse_company(body)
            if tool.startswith("mcp__") and not (servers and servers.still_approved(tool, policy.tool_servers(body))):
                raise policy.PolicyError("%s is not a tool of an approved tool server" % tool[:80])
            others = []
            for source, base in (("project", job["project"]), ("user", job["user_dir"])):
                others += policy.file_rules(os.path.join(base, ".agent", "settings.json"), base, source)
            verdict = policy.decide(company, others, locks, tool, args, job["project"])
        except Exception as e:                      # whatever cannot be judged does not run
            reason = str(e) if isinstance(e, policy.PolicyError) else \
                "the call could not be checked (%s)" % type(e).__name__
            return {"decision": "deny", "rule": None, "reason": reason, "version": None}
        value, reason = verdict.effect, verdict.reason
        if (value == "ask" and tool == "run_bash" and self.sandbox_mode != "none"
                and policy.sandbox_settings(body).get("auto_allow")):
            value, reason = "allow", "%s; it runs inside the sandbox" % reason
        elif value == "ask":
            if job["mode"] == "bypass" and not locks.get("disable_bypass"):
                value, reason = "allow", "this session runs without asking"
            else:
                value, reason = "deny", "%s; it needs approval and nobody is there to approve" % reason
        return {"decision": value, "rule": verdict.rule, "reason": reason, "version": row["version"]}

    def start_servers(self, job):
        """The tool servers of the newest company policy. No readable policy: none."""
        try:
            body = json.loads(self.store.policy(job["tenant"])["body"])
            policy.parse_company(body)
            approved = policy.tool_servers(body)
        except Exception:
            approved = {}
        return ToolServers(approved, job["user_dir"],
                           lambda command: sandbox.tool_server_words(self.sandbox_mode, job["user_dir"], command))

    def refused_paths(self, job):
        """The company's Read and Edit deny rules, as paths the sandbox refuses too. Read again for every command."""
        try:
            company, _ = policy.parse_company(json.loads(self.store.policy(job["tenant"])["body"]))
        except Exception:
            return (), ()
        return sandbox.denied(company, job["project"])

    def command(self, job, command):
        """One approved command, inside the sandbox. Its environment holds no model key."""
        temp = tenants.layout(job["user_dir"])["tmp"]
        os.makedirs(temp, exist_ok=True)
        env = {"PATH": os.pathsep.join([os.path.dirname(os.path.realpath(sys.executable)), "/usr/bin", "/bin"]),
               "HOME": job["user_dir"], "TMPDIR": temp,
               "PYTHONDONTWRITEBYTECODE": "1"}
        no_read, no_write = self.refused_paths(job)
        words, container = sandbox.command_words(self.sandbox_mode, job["user_dir"], job["project"], command,
                                                 no_read=no_read, no_write=no_write)
        if container:                           # the docker program itself needs to find the docker daemon; the command inside does not get this
            env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_CONFIG")}
        with tempfile.TemporaryFile() as out:
            process = subprocess.Popen(words, cwd=job["project"], env=env,
                                       stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                       start_new_session=True)
            try:
                code = process.wait(timeout=COMMAND_SECONDS)
            except subprocess.TimeoutExpired:
                code = None
            finally:
                kill(process)                   # also anything it left running in the background
                sandbox.stop_container(container)
                process.wait()
            out.seek(0)
            text = out.read(MAX_OUTPUT + 1).decode("utf-8", "replace")
        if len(text) > MAX_OUTPUT:
            text = text[:MAX_OUTPUT] + "\n... cut off. Ask for less."
        return code, text

    # ------------------------------------------------------------ one message
    def run(self, user_dir, project, session_file, task, tenant, mode="ask"):
        """Returns {"text", "tools", "tokens_read", "decisions", "servers_refused"} or {"error"}."""
        job = {"tenant": tenant, "user_dir": user_dir, "project": project, "mode": mode}
        errors = tempfile.TemporaryFile()
        os.makedirs(tenants.layout(user_dir)["tmp"], exist_ok=True)
        # the proxy is told name@tenant, never a bare name, and which tenant's key to use
        token = self.proxy.tokens.issue(tenants.user_id(tenant, tenants.owner_of(user_dir)[1]),
                                        os.path.basename(session_file), TURN_SECONDS + 60, tenant=tenant)
        words = sandbox.engine_words(self.sandbox_mode, ENGINE, sdk_folder(), user_dir, self.proxy.url)
        words += [os.path.realpath(sys.executable), os.path.realpath(os.path.join(ENGINE, "turn.py"))]
        process = subprocess.Popen(words, cwd=project,
                                   env=self.environment(user_dir, token), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=errors, start_new_session=True)
        timer = threading.Timer(TURN_SECONDS, kill, [process])
        timer.start()
        approved, seen, decisions = {}, set(), []
        servers = None

        def send(message):
            process.stdin.write((json.dumps(message) + "\n").encode())
            process.stdin.flush()

        try:
            servers = self.start_servers(job)
            send({"type": "start", "task": task, "model": self.model, "session_file": session_file,
                  "servers": servers.offered()})
            while True:
                line = process.stdout.readline(MAX_LINE)
                if not line:
                    raise Broken("the engine stopped without finishing")
                message = json.loads(line)
                kind = message["type"]
                if kind == "tool_request":
                    number, tool, args = message["id"], message["tool"], message["args"]
                    if (type(number) is not int or number in seen or not isinstance(tool, str)
                            or not isinstance(args, dict) or len(seen) >= MAX_REQUESTS):
                        raise Broken("a bad tool request")
                    seen.add(number)
                    approved.clear()            # an approval is only good for the call it was given for
                    verdict = self.decide(job, tool, args, servers)
                    decisions.append(dict(verdict, tool=tool[:64], args=args))
                    if verdict["decision"] == "allow" and (tool == "run_bash" or tool.startswith("mcp__")):
                        approved[number] = (tool, args)         # what runs is what was judged
                    send({"type": "decision", "id": number, "value": verdict["decision"], "reason": verdict["reason"]})
                elif kind == "run":
                    number = message["id"]
                    granted = approved.pop(number, None) if type(number) is int else None
                    if granted is None:
                        send({"type": "output", "id": number, "error": "that call was not approved"})
                        continue
                    tool, args = granted
                    if tool != "run_bash":
                        text, bad = servers.call(tool, args)
                        if len(text) > MAX_OUTPUT:
                            text = text[:MAX_OUTPUT] + "\n... cut off. Ask for less."
                        send({"type": "output", "id": number, "error" if bad else "text": text})
                        continue
                    code, text = self.command(job, args["command"])
                    if code is None:
                        send({"type": "output", "id": number, "error": "the command took too long"})
                    else:
                        send({"type": "output", "id": number, "text": "exit code %d\n%s" % (code, text)})
                elif kind == "result":
                    return dict(message["result"], decisions=decisions, servers_refused=servers.refused)
                elif kind == "error":
                    return {"error": str(message["message"])[:300], "decisions": decisions}
                else:
                    raise Broken("an unknown message")
        except (Broken, BrokenPipeError, ValueError, KeyError, TypeError, RecursionError) as e:
            errors.seek(0)
            sys.stderr.write(errors.read()[-2000:].decode("utf-8", "replace"))
            return {"error": "the engine failed: %s" % type(e).__name__, "decisions": decisions}
        finally:
            self.proxy.tokens.revoke(token)
            if servers is not None:
                servers.close()
            timer.cancel()
            kill(process)
            process.wait()
            for pipe in (process.stdin, process.stdout):
                try:
                    pipe.close()
                except OSError:
                    pass
            errors.close()
