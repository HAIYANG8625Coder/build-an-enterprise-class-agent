"""The service in front of the engine: who is asking, which folder, which conversation, and what may run. Loopback only.

  AGENTD_HOME=... MODEL_KEY=... python3 service/agentd.py            the service decides every tool call"""
import json
import os
import secrets
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import audit  # noqa: E402
import approvals  # noqa: E402
import auth  # noqa: E402
import policy  # noqa: E402
import pricing  # noqa: E402
import retention  # noqa: E402
import sandbox  # noqa: E402
from runner import PolicyRunner  # noqa: E402
from store import Store  # noqa: E402

MAX_BODY = 64 * 1024


PHONE_PAGE = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "phone.html"), encoding="utf-8").read()

RESUME_PROMPT = ("Your last run was cut off before it finished. The conversation above is saved up to the last step that "
                 "finished. The step that was running when it stopped may or may not have happened: look at the project as "
                 "it is now before you repeat anything. Then finish the task you were given.")


class Service(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port, home, runner, clock=None, idle_seconds=None, approval_seconds=None, notify=None, host="127.0.0.1"):
        super().__init__((host, port), Handler)
        self.clock = clock or auth.Clock()
        # the third timeout: a session nobody has touched for this long is closed (the turn and the model call have theirs)
        self.idle_seconds = idle_seconds if idle_seconds is not None else int(os.environ.get("AGENTD_SESSION_IDLE_SECONDS", "86400"))
        self.home = os.path.realpath(home)
        self.store = Store(os.path.join(self.home, "data", "agentd.db"))
        self.runner = runner
        runner.store = self.store
        self.book = audit.Book(self.home)
        runner.attach(self.book)
        self.busy, self.busy_lock = set(), threading.Lock()
        self.sweep_lock = threading.Lock()
        # episode 11: requests for a person. They wait here, in the service, never in the engine.
        seconds = approval_seconds if approval_seconds is not None else int(os.environ.get("AGENTD_APPROVAL_SECONDS", approvals.SECONDS))
        self.approvals = runner.approvals = approvals.Approvals(self.store, self.clock, runner.note, seconds, notify)
        for row in self.store.expire_all_waiting(self.clock.now()):     # nobody can still be waiting after a restart
            try:
                self.book.append(row["tenant"], source="service", type="approval_answered", user=row["user_id"],
                                 session=row["session_id"], target=row["id"], decision="deny", detail="the service restarted")
            except Exception as e:
                sys.stderr.write("audit: %s\n" % e)
        for row in self.store.interrupt_running():       # the service stopped in the middle of a turn
            try:
                self.book.append(row["user_id"].rsplit("@", 1)[-1], source="service", type="turn_interrupted",
                                 user=row["user_id"], session=row["id"], detail="the service restarted during the turn")
            except Exception as e:
                sys.stderr.write("audit: %s\n" % e)

    def user_dir(self, user):
        """Each user has one folder: tenants/<tenant>/<name>. The names were checked when the user was made."""
        return os.path.join(self.home, "tenants", user["tenant"], user["id"].split("@")[0])


class Handler(BaseHTTPRequestHandler):
    timeout = 30

    def log_message(self, *args):
        pass

    def reply(self, status, body):
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def error(self, status, code, message):
        self.reply(status, {"error": code, "message": message})

    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    def do_DELETE(self):
        self.route("DELETE")

    def do_PUT(self):
        self.route("PUT")

    def route(self, method):
        if method == "GET" and self.path == "/health":
            return self.reply(200, {"ok": True})
        if method == "GET" and self.path == "/approve":      # the page holds no data; it asks for your token and calls the API
            data = PHONE_PAGE.encode()
            self.send_response(200)
            self.send_header("content-type", "text/html; charset=utf-8")
            self.send_header("content-length", str(len(data)))
            self.send_header("cache-control", "no-store")
            self.end_headers()
            return self.wfile.write(data)
        # identity comes first: no path below can be reached without a user
        user = auth.user_from_header(self.server.store, self.headers.get("authorization"))
        if user is None:
            self.note(audit.SERVICE, type="refused", decision="deny", detail="no valid token")
            return self.error(401, "unauthorized", "send Authorization: Bearer <your token>")
        try:
            length = int(self.headers.get("content-length") or 0)
            body = json.loads(self.rfile.read(length) or b"{}") if 0 <= length <= MAX_BODY else None
        except (ValueError, RecursionError):
            body = None
        if not isinstance(body, dict):
            return self.error(400, "bad_request", "the body must be a small JSON object")
        parts = self.path.strip("/").split("/")
        if parts == ["approvals"] and method == "GET":
            return self.reply(200, {"approvals": self.server.approvals.listing(user)})
        if len(parts) == 2 and parts[0] == "approvals" and method == "POST":
            status, reply = self.server.approvals.answer(user, parts[1], body.get("decision"), body.get("hash"))
            if status == 404:
                self.note(user["tenant"], type="refused", decision="deny", user=user["id"], detail="not your request")
            return self.reply(status, reply)
        if parts[0] == "audit":
            return self.audit(method, user, parts, body)
        if parts[0] == "tokens":
            return self.tokens(method, user, parts, body)
        if parts == ["retention", "sweep"] and method == "POST":
            return self.sweep(user, body)
        if len(parts) == 2 and parts[0] == "people" and method == "DELETE":
            return self.erase(user, parts[1])
        if parts == ["members"] and method == "GET":
            return self.members(user)
        if parts[0] == "budgets" and len(parts) == 2 and method == "PUT":
            return self.budget(user, parts[1], body)
        if parts == ["policy"]:
            return self.policy(method, user, body)
        if parts == ["sessions"] and method == "GET":
            return self.reply(200, {"sessions": self.server.store.sessions_of(user["id"])})
        if parts == ["sessions"] and method == "POST":
            return self.new_session(user, body)
        if len(parts) >= 2 and parts[0] == "sessions":
            session = self.server.store.session(parts[1])
            # someone else's session and no such session look the same
            if session is None or session["user_id"] != user["id"]:
                self.note(user["tenant"], type="refused", decision="deny", user=user["id"], detail="not your session")
                return self.error(404, "not_found", "you have no session with that id")
            if len(parts) == 2 and method == "GET":
                return self.reply(200, {k: session[k] for k in ("id", "project", "turns", "state")})
            if parts[2:] == ["messages"] and method == "POST":
                return self.message(user, session, body)
            if parts[2:] == ["resume"] and method == "POST":
                if session["state"] != "interrupted":
                    return self.error(409, "nothing_to_resume", "this session has no interrupted turn")
                return self.message(user, session, {"text": RESUME_PROMPT}, resumed=True)
        self.error(404, "not_found", "no such path")

    def note(self, tenant, **fields):
        """One audit line from the service. False if it could not be written."""
        try:
            self.server.book.append(tenant, source="service", **fields)
            return True
        except Exception as e:
            sys.stderr.write("audit: could not write for %s: %s\n" % (tenant, e))
            return False

    def audit(self, method, user, parts, body):
        """An admin reads and checks the log of their own tenant. There is no way to name another one."""
        if user["role"] != "admin":
            self.note(user["tenant"], type="refused", decision="deny", user=user["id"], detail="audit is for admins")
            return self.error(403, "forbidden", "admins only")
        book = self.server.book
        if parts == ["audit", "verify"] and method == "POST":
            result = book.verify(user["tenant"])
            result.pop("last")
            return self.reply(200, result)
        if parts == ["audit"] and method == "GET":
            return self.reply(200, {"events": book.events(user["tenant"], body.get("user"), body.get("day"))})
        self.error(404, "not_found", "no such path")

    def members(self, user):
        """An admin sees each member of their own tenant: spend today against the cap."""
        if user["role"] != "admin":
            return self.error(403, "forbidden", "admins only")
        day = time.strftime("%Y-%m-%d", time.gmtime())
        rows = self.server.store.members(user["tenant"], day)
        self.reply(200, {"day": day, "members": [
            {"user": r["user"], "role": r["role"], "calls": r["calls"], "estimated_calls": r["estimated_calls"],
             "spent_usd": pricing.dollars(r["spent_micro"]),
             "daily_cap_usd": None if r["cap_micro"] is None else pricing.dollars(r["cap_micro"])} for r in rows]})

    def budget(self, user, target, body):
        """An admin sets the daily cap of a member of their own tenant, in USD. No cap means no calls."""
        if user["role"] != "admin":
            return self.error(403, "forbidden", "admins only")
        if target.partition("@")[2] != user["tenant"] or self.server.store.user(target) is None:
            return self.error(404, "not_found", "no such user in your tenant")
        cap = body.get("daily_cap_usd")
        if type(cap) not in (int, float) or not 0 <= cap <= 10000:
            return self.error(400, "bad_request", 'send {"daily_cap_usd": a number from 0 to 10000}')
        if not self.note(user["tenant"], type="budget_set", user=user["id"], target=target,
                         detail="daily cap $%.2f" % cap):
            return self.error(503, "unavailable", "nothing was changed: it could not be recorded")
        self.server.store.set_cap(target, int(round(cap * 1e6)))
        self.reply(200, {"user": target, "daily_cap_usd": cap})

    def policy(self, method, user, body):
        """The company policy of the admin's own tenant. Each change is a new version."""
        if user["role"] != "admin":
            return self.error(403, "forbidden", "admins only")
        store = self.server.store
        if method == "GET":
            row = store.policy(user["tenant"])
            return self.reply(200, {"version": row["version"], "policy": json.loads(row["body"])} if row
                              else {"version": 0, "policy": None})
        if method != "PUT":
            return self.error(404, "not_found", "no such path")
        base = body.get("base_version")
        try:
            if type(base) is not int:
                raise policy.PolicyError('send {"base_version": the version you changed, "policy": {...}}')
            policy.parse_company(body.get("policy"))          # a policy nobody can read must not be published
        except policy.PolicyError as e:
            return self.error(400, "bad_policy", str(e))
        if not self.note(user["tenant"], type="policy_publish", user=user["id"], detail="from version %d" % base):
            return self.error(503, "unavailable", "the change was not made: it could not be recorded")
        version = store.publish_policy(user["tenant"], base, json.dumps(body["policy"]), user["id"])
        if version is None:
            return self.error(409, "stale_version", "someone published a newer version; read it first")
        self.reply(200, {"version": version})

    def tokens(self, method, user, parts, body):
        """Admins make and revoke tokens. An admin manages their own tenant only."""
        if user["role"] != "admin":
            return self.error(403, "forbidden", "admins only")
        target = body.get("user") if method == "POST" else parts[1] if len(parts) == 2 else None
        if not isinstance(target, str) or target.partition("@")[2] != user["tenant"]:
            return self.error(404, "not_found", "no such user in your tenant")
        if not self.note(user["tenant"], type="token_create" if method == "POST" else "token_revoke",
                         user=user["id"], target=target):
            return self.error(503, "unavailable", "nothing was changed: it could not be recorded")
        if method == "POST" and len(parts) == 1:
            try:
                token = auth.create_user(self.server.store, target, body.get("role", "user"))
            except Exception:
                return self.error(400, "bad_request", "a user is name@tenant, a role is user or admin")
            return self.reply(201, {"user": target, "token": token})       # shown once
        if method == "DELETE" and self.server.store.user(target):
            self.server.store.revoke_user(target)
            return self.reply(200, {"user": target, "revoked": True})
        self.error(404, "not_found", "no such user in your tenant")

    def sweep(self, user, body):
        """Episode 13: an admin runs the retention sweep for their own company. {"dry_run": true} only counts."""
        if user["role"] != "admin":
            return self.error(403, "forbidden", "admins only")
        server = self.server
        with server.sweep_lock:
            report = retention.sweep(server.home, server.store, server.book, server.clock.now(),
                                     dry_run=bool(body.get("dry_run")), tenant=user["tenant"])
        self.reply(200, report)

    def erase(self, user, target):
        """Episode 13: an admin removes one person of their own company: folder, conversations and rows. Audit lines stay."""
        if user["role"] != "admin":
            return self.error(403, "forbidden", "admins only")
        server = self.server
        if target.partition("@")[2] != user["tenant"] or server.store.user(target) is None:
            return self.error(404, "not_found", "no such user in your tenant")
        if target == user["id"]:
            return self.error(409, "not_yourself", "an admin cannot erase themselves: ask another admin")
        if any(row["state"] == "running" for row in server.store._all("SELECT state FROM sessions WHERE user_id=?", target)):
            return self.error(409, "busy", "this person has a turn running: try again when it ends")
        with server.sweep_lock:
            removed = retention.erase_person(server.home, server.store, server.book, user["tenant"], target, user["id"])
        self.reply(200, {"user": target, "removed": removed})

    def project_dir(self, user, name):
        """The project folder, only if it really is inside this user's folder."""
        try:
            auth.check_name(name)
        except ValueError:
            return None
        base = self.server.user_dir(user)
        real = os.path.realpath(os.path.join(base, name))
        return real if real.startswith(base + os.sep) and os.path.isdir(real) else None

    def new_session(self, user, body):
        if self.project_dir(user, body.get("project")) is None:
            return self.error(404, "not_found", "you have no project with that name")
        mode = body.get("mode", "ask")
        if mode not in ("ask", "bypass", "approve"):
            return self.error(400, "bad_request", "mode is ask, approve or bypass")
        row = self.server.store.policy(user["tenant"])
        if mode == "bypass" and row and json.loads(row["body"]).get("locks", {}).get("disable_bypass"):
            return self.error(403, "bypass_disabled", "your company does not allow sessions that run without asking")
        session = "s-" + secrets.token_hex(8)
        if not self.note(user["tenant"], type="session_new", user=user["id"], session=session,
                         target=body["project"], detail="mode " + mode):
            return self.error(503, "unavailable", "no session was made: it could not be recorded")
        self.server.store.add_session(session, user["id"], body["project"], mode, now=self.server.clock.now())
        self.reply(201, {"id": session})

    def message(self, user, session, body, resumed=False):
        project = self.project_dir(user, session["project"])
        text = body.get("text")
        if project is None or not isinstance(text, str) or not text.strip():
            return self.error(400, "bad_request", 'send {"text": "..."} to a session whose project exists')
        server = self.server
        now = server.clock.now()
        if session["last_active"] is not None and now - session["last_active"] > server.idle_seconds:
            self.note(user["tenant"], type="session_expired", decision="deny", user=user["id"], session=session["id"],
                      detail="idle for more than %d seconds" % server.idle_seconds)
            return self.error(410, "session_expired", "this session was idle too long and is closed. Start a new one.")
        with server.busy_lock:                    # two turns at once would overwrite one saved conversation
            if session["id"] in server.busy:
                return self.error(409, "session_busy", "one message at a time in a session")
            server.busy.add(session["id"])
        try:
            if not self.note(user["tenant"], type="session_resumed" if resumed else "prompt", user=user["id"],
                             session=session["id"], detail="%d characters" % len(text)):   # how long, never what it said
                return self.error(503, "unavailable", "the message was not run: it could not be recorded")
            server.store.set_state(session["id"], "running", now)
            folder = sandbox.make_folder(server.user_dir(user), ".sessions")     # the engine, as the tenant's user, writes here
            result = server.runner.run(server.user_dir(user), project,
                                       os.path.join(folder, session["id"] + ".json"), text,
                                       user["tenant"], session["mode"])
            failed = "error" in result
            server.store.set_state(session["id"], "interrupted" if failed else "idle", server.clock.now())
            self.note(user["tenant"], type="message_end", user=user["id"], session=session["id"],
                      decision="error" if failed else "ok")
            if failed:
                return self.reply(502, {"error": "engine", "message": result["error"], "interrupted": True,
                                        "resume": "POST /sessions/%s/resume" % session["id"]})
            server.store.count_turn(session["id"])
            self.reply(200, result)
        finally:
            with server.busy_lock:
                server.busy.discard(session["id"])


def model_key():
    """Episode 12: the key comes from a file (a Docker secret at /run/secrets/...) when MODEL_KEY_FILE is set, so it is
    in no environment variable and `docker inspect` does not show it. MODEL_KEY still works for the Mac demos."""
    path = os.environ.get("MODEL_KEY_FILE")
    if path:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    return os.environ["MODEL_KEY"]


def main():
    if os.environ.get("AGENTD_RUN_AS"):
        os.umask(0o077)                  # episode 12: what the service makes, only the service (and the tenant's user) opens
    args = (os.environ.get("MODEL_NAME", "deepseek-flash"),
            os.environ.get("MODEL_URL", "https://api.deepseek.com/anthropic"), model_key())
    runner = PolicyRunner(*args)
    service = Service(int(os.environ.get("AGENTD_PORT", "8700")), os.environ["AGENTD_HOME"], runner,
                      host=os.environ.get("AGENTD_HOST", "127.0.0.1"))
    if os.environ.get("AGENTD_POLICY"):           # the first policy of a tenant, from a file: TENANT=path
        tenant, _, path = os.environ["AGENTD_POLICY"].partition("=")
        if service.store.policy(tenant) is None:
            with open(path, encoding="utf-8") as f:
                body = json.load(f)
            policy.parse_company(body)
            service.store.publish_policy(tenant, 0, json.dumps(body), "setup")
    seconds = int(os.environ.get("AGENTD_SWEEP_SECONDS", "86400"))      # episode 13: the retention sweep, once a day
    if seconds > 0:
        def daily():
            while True:
                time.sleep(seconds)
                try:
                    with service.sweep_lock:
                        retention.sweep(service.home, service.store, service.book, service.clock.now())
                except Exception as e:
                    sys.stderr.write("retention sweep failed: %s\n" % e)
        threading.Thread(target=daily, daemon=True).start()
    print("agentd listening on %s:%d (%s)" % (service.server_address[0], service.server_address[1], type(runner).__name__), flush=True)
    service.serve_forever()


if __name__ == "__main__":
    main()
