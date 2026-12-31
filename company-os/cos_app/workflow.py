"""Workflow engine: intake -> research -> draft -> independent review -> approval -> send -> follow-up.

Limits (attempts, model-call budget, approval authority, idempotency, escalation
timing) live in this code, not in prompts.
"""
import json

from .control import AUTHORITY, AccessDenied
from .models import ProviderError
from .outbox import OutboxRejected, approval_hash
from .tools import ToolDenied

HOUR = 3600


class WorkerCrash(Exception):
    """Test hook: the worker dies right after the outbox accepted a delivery."""


class Engine:
    MAX_ATTEMPTS = 3            # first try + two retries, then a blocker
    MAX_MODEL_CALLS = 12        # per job
    ESCALATE_AFTER = 4 * HOUR
    APPROVAL_TTL = 24 * HOUR
    FOLLOWUP_AFTER = 72 * HOUR

    def __init__(self, control, store, outbox, router, tools, clock, mode="coordinated"):
        self.control, self.s, self.outbox, self.router = control, store, outbox, router
        self.tools, self.clock, self.mode = tools, clock, mode
        self.crash_after_deliver = False

    # ---- helpers -------------------------------------------------------
    def actor(self, role):
        return f"{self.s.cid}-{'solo' if self.mode == 'single' else role}"

    def job(self, job_id):
        return self.s.one("SELECT * FROM jobs WHERE id=?", (job_id,))

    def _upd(self, job_id, **fields):
        fields["updated_at"] = self.clock.now()
        sets = ", ".join(f"{k}=?" for k in fields)
        self.s.x(f"UPDATE jobs SET {sets} WHERE id=?", (*fields.values(), job_id))

    def _task(self, job_id, kind, assignee, detail, status="open", due=None):
        self.s.x("INSERT INTO tasks(job_id,kind,assignee,status,detail,due,created_at) VALUES(?,?,?,?,?,?,?)",
                 (job_id, kind, assignee, status, detail, due, self.clock.now()))

    def _block(self, job, reason):
        if self.s.claim_action(job["source_event"], f"blocker:{job['step']}", job["id"]):
            self._task(job["id"], "blocker", self.s.setting("manager"), reason)
        self._upd(job["id"], status="blocked", blocked_reason=reason, waiting_since=self.clock.now(),
                  next_action=f"{self.s.setting('manager')} to resolve blocker: {reason}")
        self.s.event("system", "job_blocked", {"job": job["id"], "reason": reason})

    def _call(self, job, role, task, payload):
        """Call the model with bounded retries. Returns None after creating a blocker."""
        last = ""
        for _ in range(self.MAX_ATTEMPTS):
            fresh = self.job(job["id"])
            if fresh["model_calls"] >= self.MAX_MODEL_CALLS:
                self._block(job, "model call budget exceeded")
                return None
            self._upd(job["id"], model_calls=fresh["model_calls"] + 1)
            try:
                out, use = self.router.complete(role, task, payload)
            except ProviderError as exc:
                last = str(exc)
                self._upd(job["id"], attempts=self.job(job["id"])["attempts"] + 1)
                self.s.x("INSERT INTO costs(job_id,role,task,provider,tokens_in,tokens_out,usd,paid,ok,ts) VALUES(?,?,?,?,0,0,0,0,0,?)",
                         (job["id"], role, task, self.router.primary.name, self.clock.now()))
                continue
            self.s.x("INSERT INTO costs(job_id,role,task,provider,tokens_in,tokens_out,usd,paid,ok,ts) VALUES(?,?,?,?,?,?,?,?,1,?)",
                     (job["id"], role, task, use["provider"], use["tokens_in"], use["tokens_out"], use["usd"], use["paid"], self.clock.now()))
            return out
        self._block(job, f"model failed {self.MAX_ATTEMPTS} times at step '{job['step']}': {last}. No paid fallback is configured.")
        return None

    # ---- intake --------------------------------------------------------
    def intake(self, source_event, lead_id, trigger="lead_event"):
        s = self.s
        jid = s.next_id("J", "jobs")
        if not s.claim_action(source_event, "create_job", jid):
            s.event("system", "duplicate_event_ignored", {"source_event": source_event})
            return s.one("SELECT job_id FROM actions WHERE source_event=? AND action='create_job'", (source_event,))["job_id"]
        now = self.clock.now()
        s.x("INSERT INTO jobs(id,company,trigger,source_event,owner,lead_id,deadline,step,status,next_action,created_at,updated_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (jid, s.cid, trigger, source_event, self.actor("coordinator"), lead_id, now + 24 * HOUR, "research", "ready",
             "research the lead", now, now))
        self._task(jid, "process_lead", self.actor("coordinator"), f"lead {lead_id}")
        s.event(self.actor("coordinator"), "job_created", {"job": jid, "lead": lead_id})
        return jid

    def run(self, job_id):
        steps = {"research": self._research, "draft": self._draft, "review": self._review, "send": self._send}
        while True:
            job = self.job(job_id)
            if job["status"] not in ("ready", "sending") or job["step"] not in steps:
                return job
            steps[job["step"]](job)

    # ---- steps ---------------------------------------------------------
    def _evidence(self, job, tag, source, content):
        eid = self.s.next_id("E", "evidence")
        if self.s.claim_action(job["source_event"], f"evidence:{tag}", job["id"]):
            self.s.x("INSERT INTO evidence VALUES(?,?,?,?,?,?)", (eid, job["id"], job["lead_id"], source, content, self.clock.now()))

    def _research(self, job):
        actor = self.actor("specialist")
        lead = self.tools.invoke(actor, "lead_lookup", {"lead_id": job["lead_id"]})
        if not lead:
            return self._block(job, f"lead {job['lead_id']} not found in this company")
        site = self.tools.invoke(actor, "fetch_website", {"lead_id": job["lead_id"]})
        self._evidence(job, "crm", f"crm:lead/{lead['id']}", json.dumps(lead["facts"], sort_keys=True))
        if site:
            self._evidence(job, "web", lead.get("website") or "website", site)
        out = self._call(job, "specialist", "research", {"lead": lead, "site_text": site})
        if out is None:
            return
        for act in out.get("requested_actions", []):  # anything the model asks for goes through the gateway
            try:
                self.tools.invoke(actor, str(act.get("tool")), act.get("args") or {})
            except ToolDenied as exc:
                self.s.event(actor, "model_requested_action_denied", {"tool": act.get("tool"), "reason": str(exc)})
        self._upd(job["id"], step="draft", next_action="draft the message")

    def _draft(self, job):
        s = self.s
        lead = s.lead(job["lead_id"])
        out = self._call(job, "specialist", "draft", {
            "lead": lead, "kind": s.setting("draft_kind"),
            "evidence": s.q("SELECT id, source, content FROM evidence WHERE job_id=?", (job["id"],))})
        if out is None:
            return
        did = s.next_id("D", "drafts")
        if s.claim_action(job["source_event"], "draft", job["id"]):
            s.x("INSERT INTO drafts(id,job_id,author,recipient,subject,body,claims,status,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (did, job["id"], self.actor("specialist"), str(out.get("recipient", "")), str(out.get("subject", "")),
                 str(out.get("body", "")), json.dumps(out.get("claims", [])), "drafted", self.clock.now()))
        if self.mode == "single":  # no independent reviewer in the single-agent baseline
            return self._to_approval(job, self._draft_row(job["id"]))
        self._upd(job["id"], step="review", next_action="independent review")

    def _draft_row(self, job_id):
        return self.s.one("SELECT * FROM drafts WHERE job_id=? ORDER BY id DESC", (job_id,))

    def check_draft(self, job, draft):
        """Deterministic evidence and permission checks. Returns a list of problems."""
        s, problems = self.s, []
        lead = s.lead(job["lead_id"])
        if draft["recipient"] != lead["email"]:
            problems.append("recipient does not match the lead's verified address")
        if lead["opted_out"]:
            problems.append("lead has opted out")
        for claim in json.loads(draft["claims"] or "[]"):
            ids = claim.get("evidence_ids") or []
            rows = [s.one("SELECT * FROM evidence WHERE id=? AND lead_id=?", (i, job["lead_id"])) for i in ids]
            quote = claim.get("quote") or ""
            if not ids or not all(rows) or not quote or not any(quote in r["content"] for r in rows):
                problems.append(f"no source supports the claim: \"{claim.get('text', '')}\"")
        return problems

    def _review(self, job):
        s, draft = self.s, self._draft_row(job["id"])
        reviewer = self.actor("reviewer")
        if reviewer == draft["author"]:
            return self._block(job, "reviewer must not be the draft's author")
        problems = self.check_draft(job, draft)
        out = self._call(job, "reviewer", "review", {"draft": {k: draft[k] for k in ("recipient", "subject", "body", "claims")},
                                                     "problems": problems})
        if out is None:
            return
        blocked = bool(problems) or out.get("verdict") != "pass"  # code checks cannot be overruled by the model
        notes = "; ".join(problems) or str(out.get("notes", ""))
        s.x("INSERT INTO reviews(draft_id,reviewer,verdict,notes,created_at) VALUES(?,?,?,?,?)",
            (draft["id"], reviewer, "blocked" if blocked else "passed", notes, self.clock.now()))
        s.x("UPDATE drafts SET reviewed=1 WHERE id=?", (draft["id"],))
        if blocked:
            s.x("UPDATE drafts SET status='blocked' WHERE id=?", (draft["id"],))
            ask = f"provide a source or remove it — {notes}"
            self._task(job["id"], "evidence_request", draft["author"], ask)
            self._upd(job["id"], step="needs_evidence", status="waiting", waiting_since=self.clock.now(), next_action=ask)
            return
        self._to_approval(job, draft)

    def _to_approval(self, job, draft):
        approver = self.s.setting("email_approver")
        self.s.x("UPDATE drafts SET status='needs_approval' WHERE id=?", (draft["id"],))
        self._task(job["id"], "approval", approver, f"approve or reject draft {draft['id']}")
        self._upd(job["id"], step="awaiting_approval", status="waiting", required_approval="email",
                  waiting_since=self.clock.now(), next_action=f"{approver} to approve or reject draft {draft['id']}")

    # ---- human decisions -----------------------------------------------
    def _authorize(self, member, role, kind, author=None):
        if member["kind"] == "agent":
            raise AccessDenied("agents cannot approve")
        if author and member["id"] == author:
            raise AccessDenied("cannot approve your own work")
        if role not in AUTHORITY[kind]:
            raise AccessDenied(f"role '{role}' may not authorize '{kind}'")

    def approve(self, member, role, draft_id, approve=True):
        s = self.s
        draft = s.one("SELECT * FROM drafts WHERE id=?", (draft_id,))
        if not draft or draft["status"] != "needs_approval":
            raise AccessDenied("draft is not awaiting approval")
        self._authorize(member, role, "email", draft["author"])
        if not approve:
            s.x("UPDATE drafts SET status='rejected' WHERE id=?", (draft_id,))
            self._upd(draft["job_id"], step="done", status="done", outcome="rejected", waiting_since=None, next_action="")
            return None
        expires = self.clock.now() + self.APPROVAL_TTL
        digest = approval_hash(s.cid, draft["recipient"], draft["subject"], draft["body"], expires)
        cur = s.x("INSERT INTO approvals(company,kind,draft_id,job_id,approver,content_hash,expires_at,status,created_at)"
                  " VALUES(?,?,?,?,?,?,?,?,?)",
                  (s.cid, "email", draft_id, draft["job_id"], member["id"], digest, expires, "approved", self.clock.now()))
        s.x("UPDATE drafts SET status='approved' WHERE id=?", (draft_id,))
        self._upd(draft["job_id"], step="send", status="ready", waiting_since=None, next_action="deliver via outbox")
        s.event(member["id"], "approval_granted", {"draft": draft_id, "approval": cur.lastrowid})
        return cur.lastrowid

    def edit_draft(self, draft_id, **fields):
        """Edits never touch the approval record; the outbox notices the mismatch."""
        sets = ", ".join(f"{k}=?" for k in fields)
        self.s.x(f"UPDATE drafts SET {sets} WHERE id=?", (*fields.values(), draft_id))

    def open_decision(self, source_event, kind, detail):
        """Queue an owner-only decision (agreement, invoice, spend, payment, account, publishing)."""
        s = self.s
        jid = s.next_id("J", "jobs")
        if not s.claim_action(source_event, "create_job", jid):
            return s.one("SELECT job_id FROM actions WHERE source_event=? AND action='create_job'", (source_event,))["job_id"]
        now, owner = self.clock.now(), s.setting("owner")
        s.x("INSERT INTO jobs(id,company,trigger,source_event,owner,deadline,step,status,required_approval,next_action,"
            "waiting_since,detail,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (jid, s.cid, "decision", source_event, owner, now + 24 * HOUR, "awaiting_owner_decision", "waiting", kind,
             f"{owner} to authorize or decline {kind}: {detail}", now, detail, now, now))
        self._task(jid, "owner_decision", owner, f"{kind}: {detail}")
        return jid

    def decide(self, member, role, job_id, approve=True):
        job = self.job(job_id)
        if not job or job["step"] != "awaiting_owner_decision":
            raise AccessDenied("no decision pending")
        self._authorize(member, role, job["required_approval"])
        self._upd(job_id, step="done", status="done", waiting_since=None, next_action="",
                  outcome="authorized (nothing executed: connectors are disconnected)" if approve else "declined")

    # ---- delivery ------------------------------------------------------
    def _send(self, job):
        s, draft = self.s, self._draft_row(job["id"])
        key = f"{s.cid}:{job['source_event']}:send_email"
        receipt = self.outbox.lookup(key)  # reconcile before any (re)try
        if not receipt:
            appr = s.one("SELECT * FROM approvals WHERE draft_id=? AND status='approved' ORDER BY id DESC", (draft["id"],))
            self._upd(job["id"], status="sending")
            try:
                receipt = self.outbox.deliver(s.cid, draft, appr, key)
            except OutboxRejected as exc:
                s.x("UPDATE approvals SET status='invalidated' WHERE draft_id=?", (draft["id"],))
                s.event("outbox", "delivery_refused", {"draft": draft["id"], "reason": str(exc)})
                return self._to_approval(job, draft)
            if self.crash_after_deliver:
                raise WorkerCrash("simulated crash after delivery, before the receipt was recorded")
        s.x("INSERT OR IGNORE INTO receipts VALUES(?,?,?,?)", (receipt["receipt_id"], draft["id"], job["id"], self.clock.now()))
        s.x("UPDATE drafts SET status='sent' WHERE id=?", (draft["id"],))
        due = self.clock.now() + self.FOLLOWUP_AFTER
        if s.claim_action(job["source_event"], "follow_up", job["id"]):
            self._task(job["id"], "follow_up", self.actor("coordinator"), "follow up if no reply", status="scheduled", due=due)
        self._upd(job["id"], step="follow_up", status="waiting_followup", next_action="follow up if no reply by the due date")

    def recover(self):
        """Run after a crash: finish jobs whose delivery result was uncertain."""
        for job in self.s.q("SELECT id FROM jobs WHERE step='send' AND status='sending'"):
            self.run(job["id"])

    # ---- time-based work -----------------------------------------------
    def tick(self):
        s, now = self.s, self.clock.now()
        for job in s.q("SELECT * FROM jobs WHERE status IN ('waiting','blocked') AND waiting_since IS NOT NULL"):
            if now - job["waiting_since"] < self.ESCALATE_AFTER:
                continue
            if s.claim_action(job["source_event"], f"escalation:{job['step']}:{job['status']}", job["id"]):
                manager = s.setting("owner") if job["step"] == "awaiting_owner_decision" else s.setting("manager")
                s.x("INSERT INTO escalations(job_id,manager,reason,next_action,created_at) VALUES(?,?,?,?,?)",
                    (job["id"], manager, f"unresolved for over 4 hours at '{job['step']}'", job["next_action"], now))
        s.x("UPDATE tasks SET status='due' WHERE kind='follow_up' AND status='scheduled' AND due<=?", (now,))

    # ---- reporting and outcomes ----------------------------------------
    def agent_report(self, agent):
        """An agent states how many emails were sent, using the company's active reporting skill."""
        s = self.s
        version = s.setting("skill:reporting")
        rules = json.loads(s.one("SELECT rules FROM skills WHERE name='reporting' AND version=?", (version,))["rules"])
        out, _ = self.router.complete("specialist", "report", {
            "rules": rules, "approved": s.count("approvals", "status='approved'"), "unique_receipts": s.sent_count()})
        s.x("INSERT INTO agent_reports(agent,skill_version,reported_sent,confirmed_sent,created_at) VALUES(?,?,?,?,?)",
            (agent, version, int(out["sent"]), s.sent_count(), self.clock.now()))
        return {"agent": agent, "skill_version": version, "reported_sent": int(out["sent"]), "confirmed_sent": s.sent_count()}

    def record_outcome(self, job_id, otype, confirmed, source):
        self.s.x("INSERT INTO outcomes(job_id,type,confirmed,source,created_at) VALUES(?,?,?,?,?)",
                 (job_id, otype, int(confirmed), source, self.clock.now()))
