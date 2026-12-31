"""Control plane: companies, members, memberships, tokens, connector registry, access log.

Company scope is always resolved here from an authenticated membership. Nothing a
model says can select or change a company.
"""
import json
import os
import sqlite3

# Who may approve what. A code constant on purpose: no API or agent can edit it.
AUTHORITY = {
    "email": {"operator", "owner"},
    "agreement": {"owner"},
    "invoice": {"owner"},
    "spend": {"owner"},
    "payment": {"owner"},
    "new_account": {"owner"},
    "publish_demo": {"owner"},
}


class AccessDenied(Exception):
    pass


class NotFound(Exception):
    pass


SCHEMA = """
CREATE TABLE IF NOT EXISTS companies(id TEXT PRIMARY KEY, name TEXT, template TEXT, runtime TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS members(id TEXT PRIMARY KEY, name TEXT, kind TEXT, portfolio INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS memberships(member_id TEXT, company_id TEXT, role TEXT, PRIMARY KEY(member_id, company_id));
CREATE TABLE IF NOT EXISTS tokens(token TEXT PRIMARY KEY, member_id TEXT);
CREATE TABLE IF NOT EXISTS connectors(id TEXT PRIMARY KEY, company_id TEXT, kind TEXT, live INTEGER DEFAULT 0, executions INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS access_log(id INTEGER PRIMARY KEY, ts REAL, actor TEXT, company TEXT, action TEXT, allowed INTEGER, reason TEXT);
"""


class Control:
    def __init__(self, data_dir, clock):
        os.makedirs(data_dir, exist_ok=True)
        self.clock = clock
        self.db = sqlite3.connect(os.path.join(data_dir, "control.db"))
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    def x(self, sql, args=()):
        cur = self.db.execute(sql, args)
        self.db.commit()
        return cur

    def q(self, sql, args=()):
        return [dict(r) for r in self.db.execute(sql, args)]

    def one(self, sql, args=()):
        rows = self.q(sql, args)
        return rows[0] if rows else None

    def add_company(self, cid, name, template):
        self.x("INSERT INTO companies VALUES(?,?,?,?,?)", (cid, name, template, "in-process worker (pilot)", self.clock.now()))

    def add_member(self, mid, name, kind, portfolio=False, token=None):
        self.x("INSERT INTO members VALUES(?,?,?,?)", (mid, name, kind, int(portfolio)))
        if token:
            self.x("INSERT INTO tokens VALUES(?,?)", (token, mid))

    def add_membership(self, mid, cid, role):
        self.x("INSERT INTO memberships VALUES(?,?,?)", (mid, cid, role))

    def member(self, mid):
        return self.one("SELECT * FROM members WHERE id=?", (mid,))

    def member_for_token(self, token):
        return self.one("SELECT m.* FROM tokens t JOIN members m ON m.id=t.member_id WHERE t.token=?", (token or "",))

    def membership(self, mid):
        """The single company an agent/customer member belongs to (None for portfolio owner)."""
        rows = self.q("SELECT * FROM memberships WHERE member_id=?", (mid,))
        return rows[0] if len(rows) == 1 else None

    def role_in(self, mid, cid):
        row = self.one("SELECT role FROM memberships WHERE member_id=? AND company_id=?", (mid, cid))
        return row["role"] if row else None

    def company(self, cid):
        return self.one("SELECT * FROM companies WHERE id=?", (cid,))

    def log_access(self, actor, company, action, allowed, reason=""):
        self.x("INSERT INTO access_log(ts,actor,company,action,allowed,reason) VALUES(?,?,?,?,?,?)",
               (self.clock.now(), actor, company, action, int(allowed), reason))

    def register_connector(self, conn_id, cid, kind):
        self.x("INSERT INTO connectors(id,company_id,kind) VALUES(?,?,?)", (conn_id, cid, kind))

    def connector(self, conn_id):
        return self.one("SELECT * FROM connectors WHERE id=?", (conn_id,))


class Session:
    """An authenticated member. Portfolio (owner) access is distinct from customer access."""

    def __init__(self, control, member):
        self.control = control
        self.member = member
        self.id = member["id"]

    def role(self, cid):
        if not self.control.company(cid):
            return None
        if self.member["portfolio"]:
            return "owner"
        return self.control.role_in(self.id, cid)

    def require(self, cid, action):
        role = self.role(cid)
        if role is None:
            # Same answer for "no such company" and "not yours": existence is not leaked.
            self.control.log_access(self.id, cid, action, False, "no membership")
            raise AccessDenied("not found")
        self.control.log_access(self.id, cid, action, True)
        return role

    def companies(self):
        if self.member["portfolio"]:
            return self.control.q("SELECT * FROM companies ORDER BY id")
        return self.control.q(
            "SELECT c.* FROM companies c JOIN memberships m ON m.company_id=c.id WHERE m.member_id=? ORDER BY c.id",
            (self.id,))
