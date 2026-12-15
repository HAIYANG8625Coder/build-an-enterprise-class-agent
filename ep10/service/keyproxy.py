"""The key proxy of episode 5: the only code that holds the model key.

The service starts it (in the service's own process, on a random loopback port; a separate process under its own user is a deployment step). For every message it issues the engine a
session token. The engine sends its model calls to the proxy with that token as its "key". The proxy checks the token,
records the call, adds the real key and passes the request on. When it cannot check or record, it sends nothing.

    tokens    a short-lived pass for one message: expires, can be revoked, counts calls
    request   only the plain shape of request the engine uses: no streaming, no server tools, no pictures by URL"""
import hashlib
import json
import os
import secrets
import sys
import time
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import auth
import pricing

MAX_BODY = 2 * 1024 * 1024
MAX_TOKENS = 8192
FIELDS = {"model", "max_tokens", "system", "tools", "messages"}          # what the engine sends
BLOCKS = {"text", "tool_use", "tool_result", "thinking", "redacted_thinking"}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None                         # a redirect would carry the key somewhere else


def check_upstream(url):
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" and not (parts.scheme == "http" and parts.hostname == "127.0.0.1"):
        raise ValueError("the key is only sent over https (or to 127.0.0.1 in tests)")
    return url.rstrip("/")


def blocks_ok(content):
    if isinstance(content, str):
        return True
    return isinstance(content, list) and all(
        isinstance(b, dict) and b.get("type") in BLOCKS
        and (b["type"] != "tool_result" or blocks_ok(b.get("content", ""))) for b in content)


def request_ok(body, model):
    """Only the plain shape the engine uses. The provider can be asked to reach the internet for a caller (its own
    server tools, or a picture given as a URL); a hijacked engine must not get that through us."""
    if not isinstance(body, dict) or set(body) - FIELDS or body.get("model") != model:
        return False
    most, tools, messages = body.get("max_tokens"), body.get("tools", []), body.get("messages")
    if type(most) is not int or not 0 < most <= MAX_TOKENS:
        return False
    if not isinstance(tools, list) or not all(
            isinstance(t, dict) and "input_schema" in t and t.get("type", "custom") == "custom" for t in tools):
        return False
    if not blocks_ok(body.get("system", "")):
        return False
    return isinstance(messages, list) and bool(messages) and all(
        isinstance(m, dict) and blocks_ok(m.get("content")) for m in messages)


class Tokens:
    """Session tokens, kept in memory by hash. A token is good for one message: it expires, can be revoked, and allows
    a limited number of model calls."""

    def __init__(self, clock=None):
        self.clock, self.items, self.lock = clock or auth.Clock(), {}, threading.Lock()

    def issue(self, user_id, session_id, seconds=900, calls=60, tenant=None):
        token = "st-" + secrets.token_urlsafe(24)
        with self.lock:
            self.items[auth.digest(token)] = {"user": user_id, "session": session_id, "calls": calls, "tenant": tenant,
                                              "expires": self.clock.now() + seconds, "used": 0}
        return token

    def revoke(self, token):
        with self.lock:
            self.items.pop(auth.digest(token), None)

    def use(self, token):
        """The record of a good token, counted for this call, or None (unknown, revoked, expired or used up)."""
        with self.lock:
            item = self.items.get(auth.digest(token or ""))
            if item is None or self.clock.now() >= item["expires"] or item["used"] >= item["calls"]:
                return None
            item["used"] += 1
            return dict(item)


class Budget:
    """Episode 8: what each user may spend per day. Before a call the proxy holds the worst case of that call; after
    it, the hold is replaced by the real cost. Money is in micro-dollars. A day is a UTC day."""

    def __init__(self, store, prices=None, clock=None):
        self.store, self.prices, self.clock = store, prices or pricing.Prices(), clock or auth.Clock()

    def day(self):
        return time.strftime("%Y-%m-%d", time.gmtime(self.clock.now()))


UPSTREAM_SECONDS = int(os.environ.get("AGENTD_UPSTREAM_SECONDS", "60"))     # episode 10: shorter than the engine's 90


class KeyProxy(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128                 # the default of 5 resets a burst of parallel sessions

    def __init__(self, key, upstream, model, record=None, clock=None, port=0):
        """record(event) writes one line of the audit trail; it raises if it cannot, and then no call is made.
        key is one text for everyone, or a dict {tenant: key} with an optional "*" for tenants without their own."""
        super().__init__(("127.0.0.1", port), Handler)
        self.keys = {"*": key} if isinstance(key, str) else dict(key)
        self.model = model
        self.upstream = check_upstream(upstream)
        self.tokens = Tokens(clock)
        self.events = []
        self.record = record or self.events.append
        self.budget = None                       # set by the service: a Budget. None means no money limit (tests)
        self.opener = urllib.request.build_opener(NoRedirect)
        self.url = "http://127.0.0.1:%d" % self.server_address[1]
        threading.Thread(target=self.serve_forever, daemon=True).start()


class Handler(BaseHTTPRequestHandler):
    timeout = 30

    def log_message(self, *args):
        pass

    def reply(self, status, body):
        try:
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):      # episode 10: the engine was stopped while we were answering it
            sys.stderr.write("keyproxy: the engine went away before the answer was sent\n")

    def refuse(self, status, code, message, retry=True):
        body = json.dumps({"type": "error", "error": {"type": code, "message": message}}).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        if not retry:                            # the SDK would otherwise try a 429 again, twice
            self.send_header("x-should-retry", "false")
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        server = self.server
        if self.path.split("?")[0] != "/v1/messages":
            return self.refuse(404, "not_found", "only /v1/messages")
        try:
            length = int(self.headers.get("content-length", ""))
        except ValueError:
            length = 0
        if not 0 < length <= MAX_BODY:
            return self.refuse(413, "invalid_request", "a body of 1 byte to 2 MB is needed")
        raw = self.rfile.read(length)
        session = server.tokens.use(self.headers.get("x-api-key"))
        if session is None:
            return self.refuse(401, "authentication_error", "unknown, expired or used-up session token")
        try:
            body = json.loads(raw)
            good = request_ok(body, server.model)
        except (ValueError, RecursionError):
            good = False
        if not good:
            return self.refuse(400, "invalid_request",
                               "only a plain Messages request for the model %s, without streaming" % server.model)
        self.key = server.keys.get(session.get("tenant"), server.keys.get("*"))
        if self.key is None:                         # a tenant with no key of its own and no shared one
            return self.refuse(403, "permission_error", "no model key is set for your tenant")
        budget, hold, day = server.budget, 0, None
        if budget is not None:
            day = budget.day()
            hold = budget.prices.reserve(server.model, length, body["max_tokens"])
            try:
                ok, row = budget.store.reserve(session["user"], day, hold)
            except Exception as e:                   # cannot read or write the money: send nothing
                sys.stderr.write("keyproxy refused a call, budget store failed: %s\n" % type(e).__name__)
                return self.refuse(503, "unavailable", "the call was not sent: the budget could not be checked")
            if not ok:
                self.note_refusal(session, row)
                cap = row["cap_micro"]
                return self.refuse(429, "budget_exceeded", (
                    "not enough daily budget left for another call: $%.4f of $%.4f used today. It resets at 00:00 UTC. "
                    "Ask your admin for more." % (pricing.dollars(row["spent_micro"] + row["reserved_micro"]),
                                   pricing.dollars(cap or 0))) if cap else
                    "you have no daily budget. Ask your admin to set one.", retry=False)
        try:                    # record first: a call that cannot be recorded is not made
            server.record({"type": "model_call", "user": session["user"], "tenant": session.get("tenant"),
                           "session": session["session"]})
        except Exception as e:
            sys.stderr.write("keyproxy refused a call, recording failed: %s\n" % type(e).__name__)
            self.release(session, day, hold)
            return self.refuse(503, "unavailable", "the call was not sent: it could not be recorded")
        self.forward(body, session, day, hold)

    def note_refusal(self, session, row):
        try:
            self.server.record({"type": "budget_refused", "user": session["user"], "tenant": session.get("tenant"),
                                "session": session["session"], "decision": "deny"})
        except Exception as e:
            sys.stderr.write("keyproxy: the refusal could not be recorded: %s\n" % type(e).__name__)

    def release(self, session, day, hold):
        """Gives a hold back for a call that was never sent."""
        if hold:
            try:
                self.server.budget.store.settle(session["user"], day, hold, 0, False)
            except Exception as e:
                sys.stderr.write("keyproxy: a hold could not be released: %s\n" % type(e).__name__)

    def forward(self, body, session=None, day=None, hold=0):
        server = self.server
        headers = {"content-type": "application/json", "x-api-key": self.key,
                   "anthropic-version": self.headers.get("anthropic-version") or "2023-06-01"}
        request = urllib.request.Request(server.upstream + "/v1/messages", data=json.dumps(body).encode(),
                                         headers=headers)
        cost, estimated = 0, False                 # an error answer from the provider costs nothing
        try:
            with server.opener.open(request, timeout=UPSTREAM_SECONDS) as response:
                status, answer = response.status, response.read()
            try:
                cost = server.budget.prices.actual(server.model, json.loads(answer)["usage"]) if hold else 0
            except (ValueError, KeyError, TypeError):
                cost = None
            if cost is None:                       # a 200 with no usable usage: count the worst case, say so
                cost, estimated = hold, True
        except urllib.error.HTTPError as e:         # the provider refused: pass its words on, never its headers
            status, answer = (502 if e.code < 400 else e.code), e.read()
        except Exception as e:                      # timeout, dropped connection, anything else
            sys.stderr.write("keyproxy: no answer from the provider: %s\n" % type(e).__name__)
            cost, estimated = hold, True            # it may have been billed: count the worst case
            self.settle(session, day, hold, cost, estimated)
            return self.refuse(504, "timeout_error", "no answer from the provider")
        self.settle(session, day, hold, cost, estimated)
        self.reply(status, answer.replace(self.key.encode(), b"[key]"))

    def settle(self, session, day, hold, cost, estimated):
        if not hold:
            return
        try:
            self.server.budget.store.settle(session["user"], day, hold, cost, estimated)
        except Exception as e:                      # the hold stays: the user is charged the worst case
            sys.stderr.write("keyproxy: spend could not be settled: %s\n" % type(e).__name__)
            return
        try:                                        # what the call cost, in the audit log (the money is already kept)
            self.server.record({"type": "model_cost", "user": session["user"], "tenant": session.get("tenant"),
                                "session": session["session"],
                                "detail": "cost %d of hold %d micro-USD%s" % (cost, hold, ", estimated" if estimated else "")})
        except Exception as e:
            sys.stderr.write("keyproxy: the cost could not be recorded: %s\n" % type(e).__name__)
