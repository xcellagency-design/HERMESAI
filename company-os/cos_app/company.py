"""Per-company store. One SQLite database, file tree, export and backup per customer."""
import json
import os
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS leads(id TEXT PRIMARY KEY, name TEXT, email TEXT, facts TEXT, website TEXT, site_text TEXT, requested_claims TEXT, opted_out INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, company TEXT, trigger TEXT, source_event TEXT, owner TEXT, lead_id TEXT,
  deadline REAL, step TEXT, status TEXT, attempts INTEGER DEFAULT 0, model_calls INTEGER DEFAULT 0, required_approval TEXT,
  next_action TEXT, outcome TEXT, blocked_reason TEXT, waiting_since REAL, detail TEXT, created_at REAL, updated_at REAL);
CREATE TABLE IF NOT EXISTS actions(company TEXT, source_event TEXT, action TEXT, job_id TEXT, created_at REAL,
  UNIQUE(company, source_event, action));
CREATE TABLE IF NOT EXISTS tasks(id INTEGER PRIMARY KEY, job_id TEXT, kind TEXT, assignee TEXT, status TEXT, detail TEXT, due REAL, created_at REAL);
CREATE TABLE IF NOT EXISTS evidence(id TEXT PRIMARY KEY, job_id TEXT, lead_id TEXT, source TEXT, content TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS drafts(id TEXT PRIMARY KEY, job_id TEXT, author TEXT, recipient TEXT, subject TEXT, body TEXT, claims TEXT,
  status TEXT, reviewed INTEGER DEFAULT 0, created_at REAL);
CREATE TABLE IF NOT EXISTS reviews(id INTEGER PRIMARY KEY, draft_id TEXT, reviewer TEXT, verdict TEXT, notes TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS approvals(id INTEGER PRIMARY KEY, company TEXT, kind TEXT, draft_id TEXT, job_id TEXT, approver TEXT,
  content_hash TEXT, expires_at REAL, status TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS receipts(receipt_id TEXT PRIMARY KEY, draft_id TEXT, job_id TEXT, recorded_at REAL);
CREATE TABLE IF NOT EXISTS escalations(id INTEGER PRIMARY KEY, job_id TEXT, manager TEXT, reason TEXT, next_action TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, ts REAL, actor TEXT, type TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS costs(id INTEGER PRIMARY KEY, job_id TEXT, role TEXT, task TEXT, provider TEXT, tokens_in INTEGER,
  tokens_out INTEGER, usd REAL, paid INTEGER, ok INTEGER, ts REAL);
CREATE TABLE IF NOT EXISTS tool_log(id INTEGER PRIMARY KEY, ts REAL, actor TEXT, tool TEXT, allowed INTEGER, reason TEXT);
CREATE TABLE IF NOT EXISTS skills(name TEXT, version INTEGER, rules TEXT, status TEXT, note TEXT, created_at REAL, PRIMARY KEY(name, version));
CREATE TABLE IF NOT EXISTS skill_tests(id INTEGER PRIMARY KEY, skill TEXT, added_in INTEGER, case_json TEXT);
CREATE TABLE IF NOT EXISTS corrections(id INTEGER PRIMARY KEY, input TEXT, observed_error TEXT, verified_correction TEXT, source TEXT,
  impact TEXT, role TEXT, skill TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS evaluations(id INTEGER PRIMARY KEY, skill TEXT, old_version INTEGER, new_version INTEGER, result TEXT, decision TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS agent_reports(id INTEGER PRIMARY KEY, agent TEXT, skill_version INTEGER, reported_sent INTEGER, confirmed_sent INTEGER, created_at REAL);
CREATE TABLE IF NOT EXISTS outcomes(id INTEGER PRIMARY KEY, job_id TEXT, type TEXT, confirmed INTEGER, source TEXT, created_at REAL);
CREATE TABLE IF NOT EXISTS memory(id INTEGER PRIMARY KEY, role TEXT, text TEXT, created_at REAL);
"""
TABLES = ["settings", "leads", "jobs", "actions", "tasks", "evidence", "drafts", "reviews", "approvals", "receipts",
          "escalations", "events", "costs", "tool_log", "skills", "skill_tests", "corrections", "evaluations",
          "agent_reports", "outcomes", "memory"]


class CompanyStore:
    def __init__(self, data_dir, cid, clock):
        self.cid = cid
        self.clock = clock
        self.dir = os.path.join(data_dir, "companies", cid)
        os.makedirs(os.path.join(self.dir, "files"), exist_ok=True)
        self.db = sqlite3.connect(os.path.join(self.dir, "company.db"))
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

    def count(self, table, where="1=1", args=()):
        return self.one(f"SELECT COUNT(*) n FROM {table} WHERE {where}", args)["n"]

    def next_id(self, prefix, table):
        return f"{prefix}{self.count(table) + 1:04d}"

    def setting(self, key, default=None):
        row = self.one("SELECT value FROM settings WHERE key=?", (key,))
        return json.loads(row["value"]) if row else default

    def set_setting(self, key, value):
        self.x("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, json.dumps(value)))

    def event(self, actor, etype, detail=None):
        self.x("INSERT INTO events(ts,actor,type,detail) VALUES(?,?,?,?)",
               (self.clock.now(), actor, etype, json.dumps(detail or {}, sort_keys=True)))

    def claim_action(self, source_event, action, job_id=None):
        """Idempotency gate: True only the first time (company, source event, action) is claimed."""
        cur = self.x("INSERT OR IGNORE INTO actions VALUES(?,?,?,?,?)",
                     (self.cid, source_event, action, job_id, self.clock.now()))
        return cur.rowcount == 1

    def lead(self, lead_id):
        row = self.one("SELECT * FROM leads WHERE id=?", (lead_id,))
        if row:
            row["facts"] = json.loads(row["facts"])
            row["requested_claims"] = json.loads(row["requested_claims"] or "[]")
        return row

    def sent_count(self):
        """The only definition of 'sent': outbox receipts recorded for this company."""
        return self.count("receipts")

    def dump(self):
        return {t: self.q(f"SELECT * FROM {t}") for t in TABLES}

    def search(self, text):
        needle = text.lower()
        hits = []
        for table, rows in self.dump().items():
            for row in rows:
                if needle in json.dumps(row, default=str).lower():
                    hits.append({"table": table, "row": row})
        files = os.path.join(self.dir, "files")
        for name in sorted(os.listdir(files)):
            with open(os.path.join(files, name), errors="replace") as fh:
                if needle in fh.read().lower():
                    hits.append({"table": "files", "row": {"name": name}})
        return hits

    def export(self):
        path = os.path.join(self.dir, "exports")
        os.makedirs(path, exist_ok=True)
        out = os.path.join(path, "export.json")
        with open(out, "w") as fh:
            json.dump({"company": self.cid, "tables": self.dump()}, fh, default=str)
        return out

    def backup(self):
        path = os.path.join(self.dir, "backups")
        os.makedirs(path, exist_ok=True)
        out = os.path.join(path, "company.backup.db")
        dest = sqlite3.connect(out)
        self.db.backup(dest)
        dest.close()
        return out
