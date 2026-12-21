"""Episode 11: a person in the loop, without a terminal.

When the policy says "ask", the run stops, a request is written down, the owner of the session is told, and the run
waits. Three things end the wait: yes, no, or the time running out (which is a no). The service never lets a request be
answered twice, after its time, by anyone but the owner, or for a call other than the one it shows."""
import hashlib
import json
import secrets
import threading

SECONDS = 300                 # how long a request waits, as the TRD says. AGENTD_APPROVAL_SECONDS changes it.
MAX_WAITING = 5               # open requests one user may have at once: a loop of asks cannot bury the phone
SHOWN = 3500                  # characters of one argument shown whole; longer ones show the start and the end
POLL = 0.05


def call_hash(tool, args):
    """A fingerprint of exactly what would run. The person approves this call, not a description of it."""
    return hashlib.sha256(json.dumps([tool, args], sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def shorten(text, limit=SHOWN):
    """A long text keeps its start and its end around a counted gap: the dangerous part of a command is often last."""
    if len(text) <= limit:
        return text
    half = limit // 2
    return "%s\n... %d characters left out ...\n%s" % (text[:half], len(text) - 2 * half, text[-half:])


def preview(tool, args):
    """What the approver sees: the real arguments, field by field. Never a summary the model wrote."""
    return {k: shorten(v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)) for k, v in args.items()}


class Approvals:
    def __init__(self, store, clock, note, seconds=None, notify=None):
        self.store, self.clock, self.note = store, clock, note
        self.seconds = SECONDS if seconds is None else seconds
        self.notify = notify
        self.events = {}                       # approval id -> Event, set when the request is answered
        self.lock = threading.Lock()

    def request(self, job, tool, args, reason, cancelled=lambda: False):
        """Writes the request, tells the owner, waits. Returns ("allow" or "deny", why)."""
        user = job["user"]
        if self.store.count_waiting(user) >= MAX_WAITING:
            return "deny", "too many requests are waiting for an answer; none was added"
        approval_id = secrets.token_hex(4)
        now = self.clock.now()
        expires = now + self.seconds
        shown = json.dumps(args, ensure_ascii=False)
        event = threading.Event()
        with self.lock:
            self.events[approval_id] = event
        try:
            self.store.add_approval(approval_id, job["tenant"], user, job["session"], tool, call_hash(tool, args),
                                    shown, reason, now, expires)
            self.note(job, type="approval_requested", tool=tool, target=approval_id, detail="expires in %d seconds" % self.seconds)
            if self.notify is not None:
                try:
                    self.notify({"id": approval_id, "user": user, "tool": tool})
                except Exception as e:                 # a message that was not sent must not decide anything
                    self.note(job, type="notify_failed", detail=type(e).__name__)
            while not event.wait(POLL):
                if cancelled():
                    break
                if self.clock.now() >= expires:
                    break
            row = self.store.approval(approval_id)
            if row["state"] == "waiting":          # nobody answered in time (or the turn ended): that is a no
                self.store.expire_approval(approval_id, self.clock.now())
                row = self.store.approval(approval_id)
            if row["state"] == "expired":
                self.note(job, type="approval_answered", tool=tool, target=approval_id, decision="deny", detail="no answer")
                return "deny", "nobody answered in %d seconds, so it was refused" % self.seconds
            return ("allow" if row["state"] == "allowed" else "deny",
                    "%s by %s" % ("approved" if row["state"] == "allowed" else "refused", row["answered_by"]))
        finally:
            with self.lock:
                self.events.pop(approval_id, None)

    def answer(self, user, approval_id, decision, shown_hash=None):
        """(status, body). Only the owner; only while waiting; only for the call that was shown."""
        row = self.store.approval(approval_id) if isinstance(approval_id, str) else None
        if row is None or row["user_id"] != user["id"]:          # someone else's request and no request look the same
            return 404, {"error": "not_found", "message": "you have no request with that id"}
        if decision not in ("allow", "deny"):
            return 400, {"error": "bad_request", "message": 'decision is "allow" or "deny"'}
        if shown_hash is not None and shown_hash != row["call_hash"]:
            return 409, {"error": "call_changed", "message": "that is not the call you were shown"}
        state = "allowed" if decision == "allow" else "denied"
        if not self.store.answer_approval(approval_id, state, user["id"], self.clock.now()):
            return 409, {"error": "closed", "message": "this request was already answered or has run out"}
        with self.lock:
            event = self.events.get(approval_id)
        if event is not None:
            event.set()
        try:
            self.note({"tenant": user["tenant"], "user": user["id"], "session": row["session_id"]},
                      type="approval_answered", tool=row["tool"], target=approval_id, decision=decision,
                      detail="by " + user["id"])
        except Exception:                          # the run writes its own line before it acts, and refuses if it cannot
            pass
        return 200, {"id": approval_id, "state": state}

    def listing(self, user):
        rows = self.store.waiting_of(user["id"], self.clock.now())
        return [{"id": r["id"], "tool": r["tool"], "hash": r["call_hash"], "reason": r["reason"],
                 "session": r["session_id"], "expires_at": r["expires_at"],
                 "call": preview(r["tool"], json.loads(r["call"]))} for r in rows]
