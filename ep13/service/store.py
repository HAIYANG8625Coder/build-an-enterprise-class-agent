"""Users, sessions and the company policy, in SQLite. A token is stored only as its SHA-256.
Only the service opens this file. Nothing the engine is given points here."""
import os
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY, tenant TEXT NOT NULL, role TEXT NOT NULL CHECK (role IN ('user','admin')),
  token_hash TEXT UNIQUE, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id), project TEXT NOT NULL,
  turns INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, mode TEXT NOT NULL DEFAULT 'ask',
  state TEXT NOT NULL DEFAULT 'idle' CHECK (state IN ('idle','running','interrupted')), last_active REAL);
CREATE TABLE IF NOT EXISTS policy_versions (
  tenant TEXT NOT NULL, version INTEGER NOT NULL, body TEXT NOT NULL, published_by TEXT NOT NULL,
  published_at REAL NOT NULL, PRIMARY KEY (tenant, version));
CREATE TABLE IF NOT EXISTS budgets (
  user_id TEXT PRIMARY KEY REFERENCES users(id), daily_cap_micro INTEGER NOT NULL CHECK (daily_cap_micro >= 0));
CREATE TABLE IF NOT EXISTS spend (
  user_id TEXT NOT NULL, day TEXT NOT NULL, spent_micro INTEGER NOT NULL DEFAULT 0,
  reserved_micro INTEGER NOT NULL DEFAULT 0, calls INTEGER NOT NULL DEFAULT 0,
  estimated_calls INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (user_id, day));
CREATE TABLE IF NOT EXISTS approvals (
  id TEXT PRIMARY KEY, tenant TEXT NOT NULL, user_id TEXT NOT NULL REFERENCES users(id), session_id TEXT NOT NULL,
  tool TEXT NOT NULL, call_hash TEXT NOT NULL, call TEXT NOT NULL, reason TEXT NOT NULL,
  state TEXT NOT NULL DEFAULT 'waiting' CHECK (state IN ('waiting','allowed','denied','expired')),
  created_at REAL NOT NULL, expires_at REAL NOT NULL, answered_at REAL, answered_by TEXT);
"""


class Store:
    def __init__(self, path):
        self.path, self.local = path, threading.local()
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        self._db().executescript(SCHEMA)
        os.chmod(path, 0o600)

    def _db(self):                                   # one connection per thread
        db = getattr(self.local, "db", None)
        if db is None:
            db = self.local.db = sqlite3.connect(self.path, timeout=5, isolation_level=None)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA foreign_keys=ON")
        return db

    def _all(self, sql, *values):
        return [dict(r) for r in self._db().execute(sql, values)]

    def add_user(self, user_id, tenant, role, token_hash):
        """A new user, or a new token for one that exists."""
        self._db().execute(
            "INSERT INTO users VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET token_hash=excluded.token_hash, "
            "role=excluded.role", (user_id, tenant, role, token_hash, time.time()))

    def user(self, user_id):
        rows = self._all("SELECT id, tenant, role FROM users WHERE id=?", user_id)
        return rows[0] if rows else None

    def user_by_token(self, token_hash):
        rows = self._all("SELECT id, tenant, role FROM users WHERE token_hash=?", token_hash)
        return rows[0] if rows else None

    def revoke_user(self, user_id):
        self._db().execute("UPDATE users SET token_hash=NULL WHERE id=?", (user_id,))

    def add_session(self, session_id, user_id, project, mode="ask", now=None):
        now = time.time() if now is None else now
        self._db().execute("INSERT INTO sessions (id, user_id, project, created_at, mode, last_active) VALUES (?,?,?,?,?,?)",
                           (session_id, user_id, project, now, mode, now))

    def set_state(self, session_id, state, now):
        """Episode 10: idle, running (a turn is in progress) or interrupted (a turn ended without finishing)."""
        self._db().execute("UPDATE sessions SET state=?, last_active=? WHERE id=?", (state, now, session_id))

    def interrupt_running(self):
        """After a restart no turn can still be running: those sessions are interrupted. Returns their ids and owners."""
        db = self._db()
        rows = self._all("SELECT id, user_id FROM sessions WHERE state='running'")
        db.execute("UPDATE sessions SET state='interrupted' WHERE state='running'")
        return rows

    def session(self, session_id):
        rows = self._all("SELECT * FROM sessions WHERE id=?", session_id)
        return rows[0] if rows else None

    def sessions_of(self, user_id):
        return self._all("SELECT id, project, turns FROM sessions WHERE user_id=? ORDER BY created_at DESC", user_id)

    def count_turn(self, session_id):
        self._db().execute("UPDATE sessions SET turns=turns+1 WHERE id=?", (session_id,))

    def policy(self, tenant):
        """The newest company policy of a tenant, or None. Read again for every tool call."""
        rows = self._all("SELECT * FROM policy_versions WHERE tenant=? ORDER BY version DESC LIMIT 1", tenant)
        return rows[0] if rows else None

    def publish_policy(self, tenant, base_version, body, by):
        """Adds version base_version + 1. Returns it, or None if someone else published first (a stale base)."""
        db = self._db()
        db.execute("BEGIN IMMEDIATE")                # two admins cannot both build on the same version
        try:
            latest = db.execute("SELECT MAX(version) FROM policy_versions WHERE tenant=?", (tenant,)).fetchone()[0] or 0
            if latest != base_version:
                return None
            db.execute("INSERT INTO policy_versions VALUES (?,?,?,?,?)",
                       (tenant, latest + 1, body, by, time.time()))
            return latest + 1
        finally:
            db.execute("COMMIT")

    # ------------------------------------------------------------ money (episode 8), all in micro-dollars
    def set_cap(self, user_id, micro):
        self._db().execute("INSERT INTO budgets VALUES (?,?) ON CONFLICT(user_id) DO UPDATE SET "
                           "daily_cap_micro=excluded.daily_cap_micro", (user_id, micro))

    def cap(self, user_id):
        rows = self._all("SELECT daily_cap_micro FROM budgets WHERE user_id=?", user_id)
        return rows[0]["daily_cap_micro"] if rows else None

    def spend(self, user_id, day):
        rows = self._all("SELECT * FROM spend WHERE user_id=? AND day=?", user_id, day)
        return rows[0] if rows else {"user_id": user_id, "day": day, "spent_micro": 0, "reserved_micro": 0,
                                     "calls": 0, "estimated_calls": 0}

    def reserve(self, user_id, day, amount):
        """Holds `amount` for one call, in one transaction, only if spent + reserved + amount stays under the cap.
        Returns (True, row) or (False, row). A user with no cap has no budget: refused. Raises if the store fails."""
        db = self._db()
        db.execute("BEGIN IMMEDIATE")                # two calls at once cannot both read the same room
        try:
            cap = self.cap(user_id)
            row = self.spend(user_id, day)
            if cap is None or row["spent_micro"] + row["reserved_micro"] + amount > cap:
                return False, dict(row, cap_micro=cap)
            db.execute("INSERT INTO spend (user_id, day, reserved_micro) VALUES (?,?,?) ON CONFLICT(user_id, day) "
                       "DO UPDATE SET reserved_micro=reserved_micro+excluded.reserved_micro", (user_id, day, amount))
            return True, dict(row, cap_micro=cap)
        finally:
            db.execute("COMMIT")

    def settle(self, user_id, day, reserved, actual, estimated):
        """Gives back the hold and adds what the call really cost (or, with no usage, the estimate)."""
        self._db().execute(
            "UPDATE spend SET reserved_micro=MAX(0, reserved_micro-?), spent_micro=spent_micro+?, calls=calls+1, "
            "estimated_calls=estimated_calls+? WHERE user_id=? AND day=?",
            (reserved, actual, 1 if estimated else 0, user_id, day))

    def members(self, tenant, day):
        return self._all("SELECT u.id AS user, u.role, b.daily_cap_micro AS cap_micro, "
                         "COALESCE(s.spent_micro,0) AS spent_micro, COALESCE(s.calls,0) AS calls, "
                         "COALESCE(s.estimated_calls,0) AS estimated_calls FROM users u "
                         "LEFT JOIN budgets b ON b.user_id=u.id LEFT JOIN spend s ON s.user_id=u.id AND s.day=? "
                         "WHERE u.tenant=? ORDER BY u.id", day, tenant)

    # ------------------------------------------------------------ approvals (episode 11)
    def add_approval(self, approval_id, tenant, user_id, session_id, tool, call_hash, call, reason, now, expires_at):
        self._db().execute("INSERT INTO approvals (id, tenant, user_id, session_id, tool, call_hash, call, reason, "
                           "created_at, expires_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                           (approval_id, tenant, user_id, session_id, tool, call_hash, call, reason, now, expires_at))

    def approval(self, approval_id):
        rows = self._all("SELECT * FROM approvals WHERE id=?", approval_id)
        return rows[0] if rows else None

    def waiting_of(self, user_id, now):
        """The open requests of one user that have not run out."""
        return self._all("SELECT * FROM approvals WHERE user_id=? AND state='waiting' AND expires_at>? "
                         "ORDER BY created_at", user_id, now)

    def count_waiting(self, user_id):
        return self._all("SELECT COUNT(*) AS n FROM approvals WHERE user_id=? AND state='waiting'", user_id)[0]["n"]

    def answer_approval(self, approval_id, state, by, now):
        """One answer, once, and only before the time is up: the UPDATE is the check. True if this call decided it."""
        cursor = self._db().execute(
            "UPDATE approvals SET state=?, answered_at=?, answered_by=? WHERE id=? AND state='waiting' AND expires_at>?",
            (state, now, by, approval_id, now))
        return cursor.rowcount == 1

    def expire_approval(self, approval_id, now):
        cursor = self._db().execute(
            "UPDATE approvals SET state='expired', answered_at=? WHERE id=? AND state='waiting'", (now, approval_id))
        return cursor.rowcount == 1

    def expire_all_waiting(self, now):
        """After a restart nobody is waiting for an answer any more: the requests that were open are expired."""
        rows = self._all("SELECT id, tenant, user_id, session_id FROM approvals WHERE state='waiting'")
        self._db().execute("UPDATE approvals SET state='expired', answered_at=? WHERE state='waiting'", (now,))
        return rows

    # ------------------------------------------------------------ episode 13: retention
    def old_sessions(self, cutoff):
        """Sessions nobody has touched since `cutoff` (a time), with their owner. A running turn is never old."""
        return self._all("SELECT s.id, s.user_id, u.tenant FROM sessions s JOIN users u ON u.id = s.user_id "
                         "WHERE s.last_active < ? AND s.state != 'running'", cutoff)

    def delete_session(self, session_id):
        self._db().execute("DELETE FROM sessions WHERE id=?", (session_id,))

    def clear_old_calls(self, cutoff):
        """Answered or expired requests older than `cutoff` keep their id, tool, hash and decision, and lose the call text."""
        cur = self._db().execute("UPDATE approvals SET call='[cleared]' WHERE state != 'waiting' AND created_at < ? "
                                 "AND call != '[cleared]'", (cutoff,))
        return cur.rowcount

    def delete_old_spend(self, day):
        cur = self._db().execute("DELETE FROM spend WHERE day < ?", (day,))
        return cur.rowcount

    def erase_user(self, user_id):
        """Every row about one person, children first. Returns what was removed, by table."""
        db, out = self._db(), {}
        for table, column in (("approvals", "user_id"), ("sessions", "user_id"), ("spend", "user_id"),
                              ("budgets", "user_id"), ("users", "id")):
            out[table] = db.execute("DELETE FROM %s WHERE %s=?" % (table, column), (user_id,)).rowcount
        return out

    def users_of(self, tenant=None):
        if tenant is None:
            return self._all("SELECT id, tenant, role FROM users")
        return self._all("SELECT id, tenant, role FROM users WHERE tenant=?", tenant)

    def counts(self):
        return {t: self._all("SELECT COUNT(*) AS n FROM %s" % t)[0]["n"]
                for t in ("users", "sessions", "policy_versions", "budgets", "spend", "approvals")}
