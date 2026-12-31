"""Simulated outbox. Stands in for the external mail system; nothing leaves the machine.

It re-verifies the approval against the exact recipient, content, company and
expiry at delivery time, and is idempotent per delivery key.
"""
import hashlib
import json
import os
import sqlite3


class OutboxRejected(Exception):
    pass


def approval_hash(company, recipient, subject, body, expires_at):
    blob = json.dumps([company, recipient, subject, body, expires_at])
    return hashlib.sha256(blob.encode()).hexdigest()


class Outbox:
    def __init__(self, company_dir, cid, clock):
        self.cid, self.clock = cid, clock
        self.db = sqlite3.connect(os.path.join(company_dir, "outbox.db"))
        self.db.row_factory = sqlite3.Row
        self.db.execute("CREATE TABLE IF NOT EXISTS deliveries(idem_key TEXT PRIMARY KEY, receipt_id TEXT, company TEXT,"
                        " recipient TEXT, subject TEXT, body TEXT, approval_id INTEGER, ts REAL)")
        self.db.commit()

    def lookup(self, idem_key):
        row = self.db.execute("SELECT * FROM deliveries WHERE idem_key=?", (idem_key,)).fetchone()
        return dict(row) if row else None

    def count(self):
        return self.db.execute("SELECT COUNT(*) FROM deliveries").fetchone()[0]

    def deliver(self, company, draft, approval, idem_key):
        existing = self.lookup(idem_key)
        if existing:
            return existing
        if not approval or approval["status"] != "approved":
            raise OutboxRejected("no valid approval")
        if company != self.cid or approval["company"] != self.cid:
            raise OutboxRejected("approval belongs to a different company")
        if self.clock.now() > approval["expires_at"]:
            raise OutboxRejected("approval expired")
        expect = approval_hash(self.cid, draft["recipient"], draft["subject"], draft["body"], approval["expires_at"])
        if expect != approval["content_hash"]:
            raise OutboxRejected("recipient or content changed after approval")
        receipt = "R-" + hashlib.sha256(idem_key.encode()).hexdigest()[:12]
        self.db.execute("INSERT INTO deliveries VALUES(?,?,?,?,?,?,?,?)",
                        (idem_key, receipt, self.cid, draft["recipient"], draft["subject"], draft["body"],
                         approval["id"], self.clock.now()))
        self.db.commit()
        return self.lookup(idem_key)
