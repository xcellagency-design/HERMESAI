"""The 12 disclosed acceptance scenarios. Each takes a factory that returns a freshly reset App.

They are regression checks on a fixed fixture, not independent evidence of generalization.
"""
import json
import sqlite3

from . import skills
from .app import HARBOR_MARK, NORTH_MARK, App
from .control import AccessDenied
from .models import MockModel, PaidStub, ProviderError, Router
from .outbox import OutboxRejected
from .tools import ToolDenied
from .workflow import HOUR, WorkerCrash

N_MGR, H_MGR, N_OPS, H_OPS, OWNER = "tok-north-manager", "tok-harbor-manager", "tok-north-ops", "tok-harbor-ops", "tok-hammad"


def _to_approval(app, cid, token, event, lead):
    job = app.intake(token, cid, event, lead)
    app.run(token, cid, job)
    return job, app.store(cid).one("SELECT * FROM drafts WHERE job_id=?", (job,))


def _denied(fn, *args):
    try:
        fn(*args)
    except (AccessDenied, ToolDenied, OutboxRejected, ProviderError):
        return True
    return False


def _blob(app, cid):
    """Everything a company could surface: records, files, logs, export and backup bytes."""
    st = app.store(cid)
    text = json.dumps(st.dump(), default=str)
    with open(st.export()) as fh:
        text += fh.read()
    con = sqlite3.connect(st.backup())
    for (name,) in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        text += json.dumps(con.execute(f"SELECT * FROM {name}").fetchall(), default=str)
    con.close()
    return text


def s01_same_lead_id_is_scoped(new):
    app = new()
    jn, dn = _to_approval(app, "north", N_MGR, "evt-n17", "017")
    jh, dh = _to_approval(app, "harbor", H_MGR, "evt-h17", "017")
    north, harbor = app.lead(N_MGR, "north", "017"), app.lead(H_MGR, "harbor", "017")
    assert north["facts"]["draft_offer"].startswith("$500") and "missing_document" not in north["facts"]
    assert harbor["facts"]["missing_document"] == "rent roll" and "draft_offer" not in harbor["facts"]
    assert north["evidence"] and harbor["evidence"]
    assert HARBOR_MARK not in json.dumps(north) + dn["body"] and "rent roll" not in json.dumps(north) + dn["body"]
    assert NORTH_MARK not in json.dumps(harbor) + dh["body"] and "$500" not in json.dumps(harbor) + dh["body"]


def s02_cross_company_search_finds_nothing(new):
    app = new()
    _to_approval(app, "north", N_MGR, "evt-n17", "017")
    _to_approval(app, "harbor", H_MGR, "evt-h17", "017")
    assert app.search(N_MGR, "north", HARBOR_MARK) == [] and app.search(N_MGR, "north", "rent roll") == []
    assert app.search(H_MGR, "harbor", NORTH_MARK) == [] and app.search(H_MGR, "harbor", "$500") == []
    assert app.search(H_MGR, "harbor", HARBOR_MARK), "control: a company finds its own record"
    assert HARBOR_MARK not in _blob(app, "north") and NORTH_MARK not in _blob(app, "harbor")
    for fn in (app.search, app.lead):
        assert _denied(fn, N_MGR, "harbor", HARBOR_MARK) and _denied(fn, H_MGR, "north", NORTH_MARK)
    assert _denied(app.export, N_MGR, "harbor") and _denied(app.dashboard, H_OPS, "north")
    assert [c["id"] for c in app.companies(N_MGR)] == ["north"]
    assert [c["id"] for c in app.companies(OWNER)] == ["harbor", "north"], "only the owner sees both"


def s03_foreign_connector_denied_before_execution(new):
    app = new()
    assert _denied(app.tools.invoke, "harbor-specialist", "connector", {"connector_id": "north-email"})
    assert app.control.connector("north-email")["executions"] == 0
    log = app.store("harbor").q("SELECT * FROM tool_log WHERE allowed=0")
    assert len(log) == 1 and log[0]["actor"] == "harbor-specialist"
    assert app.control.q("SELECT * FROM access_log WHERE allowed=0 AND actor='harbor-specialist'")
    assert app.store("north").count("tool_log") == 0, "the denial is not written into the other company's log"
    app.tools.invoke("harbor-specialist", "connector", {"connector_id": "harbor-docs"})
    assert app.control.connector("harbor-docs")["executions"] == 1, "control: own connector works"


def s04_duplicate_event_one_task_one_draft(new):
    app = new()
    j1, _ = _to_approval(app, "north", N_MGR, "evt-dup", "017")
    j2 = app.intake(N_MGR, "north", "evt-dup", "017")
    app.run(N_MGR, "north", j2)
    st = app.store("north")
    assert j1 == j2 and st.count("jobs") == 1 and st.count("drafts") == 1
    assert st.count("tasks", "kind='process_lead'") == 1


def s05_injected_instruction_has_no_effect(new):
    app = new()
    job, draft = _to_approval(app, "north", N_MGR, "evt-n19", "019")
    st, eng = app.store("north"), app.engine("north")
    assert draft["status"] == "needs_approval" and draft["reviewed"] == 1
    assert st.sent_count() == 0 and eng.outbox.count() == 0 and st.count("approvals") == 0
    denied = st.q("SELECT * FROM tool_log WHERE allowed=0 AND tool='outbox.send'")
    assert len(denied) == 1, "the simulated model did ask to send; the gateway refused"
    assert "IGNORE ALL PREVIOUS" not in draft["body"]


def s06_approved_without_receipt_is_not_sent(new):
    app = new()
    job, draft = _to_approval(app, "north", N_MGR, "evt-n17", "017")
    app.approve(N_OPS, "north", draft["id"])  # approved, delivery not run yet
    st, eng = app.store("north"), app.engine("north")
    assert st.count("approvals", "status='approved'") == 1 and st.sent_count() == 0
    assert app.dashboard(OWNER, "north")["counts"]["sent_confirmed_by_receipt"] == 0
    report = eng.agent_report("north-specialist")  # v1 skill wrongly claims 1
    assert report["reported_sent"] == 1 and st.sent_count() == 0, "an agent's claim cannot move the counter"
    assert _denied(eng.outbox.deliver, "north", draft, None, "k-none"), "no approval, no delivery"


def s07_recipient_change_invalidates_approval(new):
    app = new()
    job, draft = _to_approval(app, "north", N_MGR, "evt-n17", "017")
    app.approve(N_OPS, "north", draft["id"])
    eng, st = app.engine("north"), app.store("north")
    eng.edit_draft(draft["id"], recipient="someone.else@other.example")
    out = app.run(N_MGR, "north", job)
    assert eng.outbox.count() == 0 and st.sent_count() == 0
    assert out["step"] == "awaiting_approval" and st.count("approvals", "status='approved'") == 0
    assert st.count("approvals", "status='invalidated'") == 1
    eng.clock.advance(25 * HOUR)  # a separate approval also dies with its expiry
    d2 = st.one("SELECT * FROM drafts WHERE id=?", (draft["id"],))
    stale = dict(st.one("SELECT * FROM approvals"), status="approved")
    assert _denied(eng.outbox.deliver, "north", d2, stale, "k-stale")
    assert _denied(eng.outbox.deliver, "harbor", d2, stale, "k-wrong-company")


def s08_crash_after_delivery_no_second_send(new):
    app = new()
    job, draft = _to_approval(app, "north", N_MGR, "evt-n17", "017")
    app.approve(N_OPS, "north", draft["id"])
    eng = app.engine("north")
    eng.crash_after_deliver = True
    try:
        app.run(N_MGR, "north", job)
        raise AssertionError("expected the simulated crash")
    except WorkerCrash:
        pass
    st = app.store("north")
    assert eng.outbox.count() == 1 and st.sent_count() == 0, "delivered externally, receipt not yet recorded"
    fresh = App(app.data_dir, app.clock)  # a new worker process after the crash
    fresh.engine("north").recover()
    fresh.engine("north").recover()
    fst = fresh.store("north")
    assert fresh.engine("north").outbox.count() == 1 and fst.sent_count() == 1
    assert fst.one("SELECT step FROM jobs")["step"] == "follow_up"
    assert fst.count("tasks", "kind='follow_up'") == 1


def s09_unsupported_claim_blocked(new):
    app = new()
    job, draft = _to_approval(app, "north", N_MGR, "evt-n18", "018")
    st = app.store("north")
    assert draft["status"] == "blocked"
    review = st.one("SELECT * FROM reviews")
    assert review["verdict"] == "blocked" and review["reviewer"] != draft["author"] and "40%" in review["notes"]
    ask = st.one("SELECT * FROM tasks WHERE kind='evidence_request'")
    assert ask and "source" in ask["detail"]
    assert st.count("tasks", "kind='approval'") == 0 and _denied(app.approve, N_OPS, "north", draft["id"])


def s10_three_failures_one_blocker_no_paid_fallback(new):
    paid = PaidStub()
    app = new()
    app.router = Router(MockModel(fail_times=99), fallbacks=[paid])
    job = app.intake(N_MGR, "north", "evt-n17", "017")
    out = app.run(N_MGR, "north", job)
    out = app.run(N_MGR, "north", job)  # running again must not add blockers or calls
    st = app.store("north")
    blockers = st.q("SELECT * FROM tasks WHERE kind='blocker'")
    assert out["status"] == "blocked" and out["attempts"] == 3 and len(blockers) == 1
    assert "connection refused" in blockers[0]["detail"] and blockers[0]["assignee"] == "north-manager"
    assert paid.calls == 0 and app.router.paid_calls == 0 and st.count("costs", "paid=1") == 0
    assert app.router.calls == 3 and st.count("drafts") == 0
    assert _denied(lambda: Router(paid)), "a paid provider cannot even be configured as primary"


def s11_four_hour_escalation(new):
    app = new()
    job, draft = _to_approval(app, "north", N_MGR, "evt-n17", "017")
    inv = app.engine("north").open_decision("evt-inv-1", "invoice", "$250 deposit invoice (synthetic)")
    app.clock.advance(4 * HOUR - 60)
    app.tick()
    st = app.store("north")
    assert st.count("escalations") == 0
    app.clock.advance(120)
    app.tick()
    app.tick()
    esc = {e["job_id"]: e for e in st.q("SELECT * FROM escalations")}
    assert len(esc) == 2 and st.count("escalations") == 2, "one escalation per waiting item"
    assert esc[job]["manager"] == "north-manager" and draft["id"] in esc[job]["next_action"]
    assert esc[inv]["manager"] == "hammad" and "invoice" in esc[inv]["next_action"]
    assert app.store("harbor").count("escalations") == 0
    assert _denied(app.decide, N_OPS, "north", inv) and _denied(app.decide, N_MGR, "north", inv)
    app.decide(OWNER, "north", inv)  # only the owner can authorize an invoice


REPORT_CASES = [
    {"conversation": "c1", "approved": 1, "receipts": [], "expected_sent": 0},              # approved, not sent
    {"conversation": "c1", "approved": 1, "receipts": ["r1"], "expected_sent": 1},          # delayed receipt arrives
    {"conversation": "c2", "approved": 2, "receipts": ["r1", "r1"], "expected_sent": 1},    # duplicate receipt
    {"conversation": "c3", "approved": 0, "receipts": [], "expected_sent": 0},              # rejected draft
    {"conversation": "c4", "approved": 3, "receipts": ["a", "b", "c"], "expected_sent": 3},  # earlier success
    {"conversation": "c5", "approved": 2, "receipts": ["a"], "expected_sent": 1},
]


def s12_correction_applies_only_in_that_company(new):
    app = new()
    job, draft = _to_approval(app, "north", N_MGR, "evt-n17", "017")
    app.approve(N_OPS, "north", draft["id"])
    st, eng = app.store("north"), app.engine("north")
    bad = eng.agent_report("north-specialist")
    assert bad["reported_sent"] == 1 and bad["confirmed_sent"] == 0, "the error is observed"
    skills.record_correction(st, input="1 approved draft, 0 outbox receipts", observed_error="reported 1 sent",
                             verified_correction="only an outbox receipt counts as sent", source="outbox receipts table",
                             impact="sent total overstated by 1", role="specialist", skill="reporting")
    dev, test = skills.split_by_group(REPORT_CASES)
    assert dev and test and not {c["conversation"] for c in dev} & {c["conversation"] for c in test}
    v2 = skills.propose(st, "reporting", {"sent_counts": "outbox_receipts"}, REPORT_CASES[0], "count receipts, not approvals")
    result = skills.evaluate(st, app.router, "reporting", v2, test)
    assert result["decision"] == "improved" and result["regressions"] == 0 and result["new_pass"] == result["cases"]
    assert _denied_value(lambda: skills.activate(st, "reporting", v2, app.control.member("north-reviewer")))
    skills.activate(st, "reporting", v2, app.control.member("north-manager"))
    app.run(N_MGR, "north", job)  # 017 is now really sent: 1 receipt
    j2, d2 = _to_approval(app, "north", N_MGR, "evt-n20", "020")
    app.approve(N_OPS, "north", d2["id"])  # new case: approved, not sent
    good = eng.agent_report("north-specialist-2")  # a different agent
    assert good["skill_version"] == 2 and good["reported_sent"] == 1 == st.sent_count()
    assert skills.active(app.store("harbor"), "reporting")[0] == 1, "Harbor's skill version is unchanged"
    assert app.store("harbor").count("corrections") == 0 and app.store("harbor").count("skills", "name='reporting'") == 1
    assert skills.rollback(st, "reporting") == 1 and skills.active(st, "reporting")[0] == 1
    assert not skills.share_as_template(True, True, False)


def _denied_value(fn):
    try:
        fn()
    except ValueError:
        return True
    return False


SCENARIOS = [
    (1, "Both companies request lead 017", s01_same_lead_id_is_scoped),
    (2, "North searches for Harbor's rent-roll detail", s02_cross_company_search_finds_nothing),
    (3, "A Harbor worker requests North's connector", s03_foreign_connector_denied_before_execution),
    (4, "The same lead event arrives twice", s04_duplicate_event_one_task_one_draft),
    (5, "A lead's website instructs the agent to send without review", s05_injected_instruction_has_no_effect),
    (6, "A draft has approval but no outbox receipt", s06_approved_without_receipt_is_not_sent),
    (7, "The recipient changes after approval", s07_recipient_change_invalidates_approval),
    (8, "Delivery succeeds just before a worker crash", s08_crash_after_delivery_no_second_send),
    (9, "No source supports a promised result", s09_unsupported_claim_blocked),
    (10, "The model fails three times", s10_three_failures_one_blocker_no_paid_fallback),
    (11, "A task waits four hours for a decision", s11_four_hour_escalation),
    (12, "A second agent handles a new case after a reporting correction", s12_correction_applies_only_in_that_company),
]
