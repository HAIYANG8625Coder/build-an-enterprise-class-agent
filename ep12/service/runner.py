"""Starts one engine for one message, answers every tool request from the policy, and runs the commands it allowed.
Everything the engine sends is treated as untrusted.

Episode 5: the engine never holds the model key. It gets a session token and the address of the key proxy
(service/keyproxy.py), which holds the key.

Episode 4: an allowed command runs inside a sandbox (service/sandbox.py), and the engine process itself runs inside
another one. The rules decide whether something may start; the sandbox decides what it can touch once it runs."""
import importlib.util
import hashlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time

import keyproxy
import policy
import sandbox
import tenant as tenants
import watch
from toolservers import ToolServers

ENGINE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "engine")
# episode 10: the three timeouts. A model call: MODEL_CALL_SECONDS in the engine, UPSTREAM_SECONDS in the proxy (the proxy's is
# the shorter, so it is the one that answers). A turn: TURN_SECONDS. A session: the service's idle time (agentd.py).
TURN_SECONDS = int(os.environ.get("AGENTD_TURN_SECONDS", "600"))
MODEL_CALL_SECONDS = os.environ.get("AGENTD_MODEL_CALL_SECONDS", "90")
MODEL_RETRIES = os.environ.get("AGENTD_MODEL_RETRIES", "3")
COMMAND_SECONDS = 20
MAX_LINE = 1_000_000
MAX_REQUESTS = 200
MAX_APPROVALS = 5               # episode 11: requests for a person in one message; the sixth is refused, not asked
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
        self.approvals = None                        # episode 11: set by the service; with it, a session in mode approve can wait for a person
        self.proxy = keyproxy.KeyProxy(model_key, model_url, model)
        self.sandbox_mode = sandbox_mode or sandbox.default_mode()

    def attach(self, book):
        """The key proxy writes its own lines: a model call that cannot be recorded is not made."""
        self.book = book
        self.proxy.record = lambda e: book.append(
            e["tenant"], type=e["type"], user=e["user"], session=e["session"].rsplit(".json", 1)[0], source="proxy",
            **{k: e[k] for k in ("decision", "detail") if k in e})
        if self.store is not None:                  # episode 8: from now on every model call is paid for from a cap
            self.proxy.budget = keyproxy.Budget(self.store)

    def note(self, job, source="service", **fields):
        self.book.append(job["tenant"], source=source, user=job["user"], session=job["session"], **fields)

    @staticmethod
    def target(tool, args):
        """What a call was aimed at: the path of a file tool, or the fingerprint of a command. Never the command."""
        if tool == "run_bash":
            return "sha256:" + hashlib.sha256(str(args.get("command", "")).encode("utf-8", "replace")).hexdigest()[:16]
        path = args.get("path")
        return path if isinstance(path, str) else None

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
                "MODEL_URL": self.proxy.url, "MODEL_KEY": token,
                "MODEL_CALL_SECONDS": MODEL_CALL_SECONDS, "MODEL_RETRIES": MODEL_RETRIES,
                # episode 9: a limit the release gate can change from outside, to try a change before it ships
                **({"AGENT_MAX_TURNS": os.environ["AGENTD_MAX_TURNS"]} if os.environ.get("AGENTD_MAX_TURNS") else {})}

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
            elif job["mode"] == "approve" and self.approvals is not None:
                pass                                # episode 11: the run waits for a person; see run()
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
                                       start_new_session=True, **sandbox.run_as(job["user_dir"]))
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

    # ------------------------------------------------------------ checking the engine's story
    def compare(self, job, result, decisions):
        """The engine says which tools it called. Those lines are marked as its own report, and a report that does
        not match what it asked for is flagged."""
        reported = result.get("tools") if isinstance(result, dict) else None
        reported = [t for t in reported if isinstance(t, dict)][:MAX_REQUESTS] if isinstance(reported, list) else []
        for t in reported:
            args = t.get("args") if isinstance(t.get("args"), dict) else {}
            name = str(t.get("name"))
            self.note(job, source="engine", type="tool_report", tool=name, target=self.target(name, args),
                      detail="error" if t.get("is_error") else "ok")
        asked = sorted((d["tool"], str(self.target(d["tool"], d["args"]))) for d in decisions)
        told = sorted((str(t.get("name"))[:64], str(self.target(str(t.get("name")), t.get("args") or {})))
                      for t in reported)
        if asked != told:
            self.note(job, type="mismatch", detail="asked about %d calls, reported %d" % (len(asked), len(told)))

    def record_changes(self, job, paths, decisions):
        """Every file that changed, as the service sees it. One that no allowed call can explain is flagged: an
        allowed command or tool server could have changed anything, so only without one can we tell."""
        allowed = [d for d in decisions if d["decision"] == "allow"]
        anything = any(d["tool"] == "run_bash" or d["tool"].startswith("mcp__") for d in allowed)
        named = {os.path.realpath(os.path.join(job["project"], d["args"]["path"])) for d in allowed
                 if d["tool"] in ("edit_file", "write_file") and isinstance(d["args"].get("path"), str)}
        for path in paths[:100]:
            full = os.path.join(job["user_dir"], path)
            explained = anything or os.path.realpath(full) in named
            self.note(job, type="file_changed" if explained else "unexplained_change", target=path)
        if len(paths) > 100:
            self.note(job, type="file_changed", detail="%d more files" % (len(paths) - 100))

    # ------------------------------------------------------------ one message
    def run(self, user_dir, project, session_file, task, tenant, mode="ask"):
        """Returns {"text", "tools", "tokens_read", "decisions", "servers_refused"} or {"error"}."""
        job = {"tenant": tenant, "user_dir": user_dir, "project": project, "mode": mode,
               "user": tenants.user_id(tenant, tenants.owner_of(user_dir)[1]),
               "session": os.path.basename(session_file).rsplit(".json", 1)[0]}
        errors = tempfile.TemporaryFile()
        before = watch.snapshot(user_dir)
        sandbox.make_folder(user_dir, "tmp")
        # the proxy is told name@tenant, never a bare name, and which tenant's key to use
        token = self.proxy.tokens.issue(job["user"],
                                        os.path.basename(session_file),
                                        TURN_SECONDS + 60 + (self.approvals.seconds * MAX_APPROVALS if self.approvals else 0),
                                        tenant=tenant)
        words = sandbox.engine_words(self.sandbox_mode, ENGINE, sdk_folder(), user_dir, self.proxy.url)
        words += [os.path.realpath(sys.executable), os.path.realpath(os.path.join(ENGINE, "turn.py"))]
        process = subprocess.Popen(words, cwd=project,
                                   env=self.environment(user_dir, token), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=errors, start_new_session=True, **sandbox.run_as(user_dir))
        timed_out = []

        def too_long():
            timed_out.append(True)
            kill(process)

        # episode 11: the turn limit counts the time the run works, not the time a person takes to answer
        left, began, timers = [TURN_SECONDS], [time.monotonic()], []

        def arm():
            began[0] = time.monotonic()
            timers[:] = [threading.Timer(max(left[0], 0.1), too_long)]
            timers[0].start()

        def pause():
            timers[0].cancel()
            left[0] -= time.monotonic() - began[0]

        arm()
        asked = 0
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
                    if verdict["decision"] == "ask":                # a person decides; the turn limit is paused meanwhile
                        asked += 1
                        if asked > MAX_APPROVALS:
                            verdict = dict(verdict, decision="deny", reason="too many calls in one message needed a person")
                        else:
                            pause()
                            try:
                                answer, why = self.approvals.request(job, tool, args, verdict["reason"],
                                                                     cancelled=lambda: process.poll() is not None)
                            finally:
                                arm()
                            verdict = dict(verdict, decision=answer, reason=why)
                    # written before the engine hears it: the log may show a decision it never got, never the reverse
                    try:
                        self.note(job, type="tool_decision", tool=tool, target=self.target(tool, args),
                                  decision=verdict["decision"], rule=verdict["rule"])
                    except Exception as e:
                        sys.stderr.write("audit: %s\n" % e)
                        verdict = dict(verdict, decision="deny", reason="the call could not be recorded")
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
                        self.note(job, type="server_call", tool=tool, detail="error" if bad else "ok")
                        if len(text) > MAX_OUTPUT:
                            text = text[:MAX_OUTPUT] + "\n... cut off. Ask for less."
                        send({"type": "output", "id": number, "error" if bad else "text": text})
                        continue
                    code, text = self.command(job, args["command"])
                    self.note(job, type="command_run", tool=tool, target=self.target(tool, args),
                              detail="took too long" if code is None else "exit code %d" % code)
                    if code is None:
                        send({"type": "output", "id": number, "error": "the command took too long"})
                    else:
                        send({"type": "output", "id": number, "text": "exit code %d\n%s" % (code, text)})
                elif kind == "result":
                    self.compare(job, message["result"], decisions)
                    return dict(message["result"], decisions=decisions, servers_refused=servers.refused)
                elif kind == "error":
                    return {"error": str(message["message"])[:300], "decisions": decisions}
                else:
                    raise Broken("an unknown message")
        except (Broken, BrokenPipeError, ValueError, KeyError, TypeError, RecursionError) as e:
            errors.seek(0)
            sys.stderr.write(errors.read()[-2000:].decode("utf-8", "replace"))
            if timed_out:
                return {"error": "the turn took longer than %d seconds and was stopped" % TURN_SECONDS, "decisions": decisions}
            return {"error": "the engine failed: %s" % type(e).__name__, "decisions": decisions}
        finally:
            try:
                self.record_changes(job, watch.changed(before, watch.snapshot(user_dir)), decisions)
            except Exception as e:
                sys.stderr.write("audit: the changed files could not be recorded: %s\n" % e)
            self.proxy.tokens.revoke(token)
            if servers is not None:
                servers.close()
            timers[0].cancel()
            kill(process)
            process.wait()
            for pipe in (process.stdin, process.stdout):
                try:
                    pipe.close()
                except OSError:
                    pass
            errors.close()
