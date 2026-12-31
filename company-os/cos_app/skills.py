"""Per-company skill versions, corrections, evaluation and rollback.

A change is activated only when it beats the old version on held-out cases with
no regression, and only inside the company where the correction happened.
"""
import hashlib
import json


def active(store, name):
    version = store.setting(f"skill:{name}")
    row = store.one("SELECT * FROM skills WHERE name=? AND version=?", (name, version))
    return version, json.loads(row["rules"])


def record_correction(store, **c):
    store.x("INSERT INTO corrections(input,observed_error,verified_correction,source,impact,role,skill,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (c["input"], c["observed_error"], c["verified_correction"], c["source"], c["impact"], c["role"], c["skill"], store.clock.now()))


def propose(store, name, rules, failing_case, note):
    new_v = store.count("skills", "name=?", (name,)) + 1
    store.x("INSERT INTO skills VALUES(?,?,?,?,?,?)", (name, new_v, json.dumps(rules), "proposed", note, store.clock.now()))
    store.x("INSERT INTO skill_tests(skill,added_in,case_json) VALUES(?,?,?)", (name, new_v, json.dumps(failing_case)))
    return new_v


def split_by_group(cases, seed="7"):
    """Dev/test split that keeps every case of one conversation on the same side."""
    dev, test = [], []
    for case in cases:
        digest = hashlib.sha256((seed + case["conversation"]).encode()).digest()[0]
        (test if digest % 2 else dev).append(case)
    return dev, test


def run_case(router, rules, case):
    out, _ = router.complete("specialist", "report", {
        "rules": rules, "approved": case["approved"], "unique_receipts": len(set(case["receipts"]))})
    return int(out["sent"]) == case["expected_sent"]


def evaluate(store, router, name, new_v, cases):
    old_v, old_rules = active(store, name)
    new_rules = json.loads(store.one("SELECT rules FROM skills WHERE name=? AND version=?", (name, new_v))["rules"])
    old = [run_case(router, old_rules, c) for c in cases]
    new = [run_case(router, new_rules, c) for c in cases]
    regressions = sum(1 for o, n in zip(old, new) if o and not n)
    result = {"cases": len(cases), "old_pass": sum(old), "new_pass": sum(new), "regressions": regressions}
    decision = "improved" if sum(new) > sum(old) and regressions == 0 else "rejected"
    store.x("INSERT INTO evaluations(skill,old_version,new_version,result,decision,created_at) VALUES(?,?,?,?,?,?)",
            (name, old_v, new_v, json.dumps(result), decision, store.clock.now()))
    return dict(result, decision=decision)


def activate(store, name, new_v, approver):
    ev = store.one("SELECT * FROM evaluations WHERE skill=? AND new_version=? ORDER BY id DESC", (name, new_v))
    if not ev or ev["decision"] != "improved":
        raise ValueError("no evaluation shows an improvement without regression")
    if approver["kind"] == "agent":
        raise ValueError("a human must approve skill changes")
    store.set_setting(f"skill:{name}:previous", store.setting(f"skill:{name}"))
    store.set_setting(f"skill:{name}", new_v)
    store.x("UPDATE skills SET status='active' WHERE name=? AND version=?", (name, new_v))
    store.event(approver["id"], "skill_activated", {"skill": name, "version": new_v})


def rollback(store, name):
    prev = store.setting(f"skill:{name}:previous")
    if prev is None:
        raise ValueError("nothing to roll back to")
    store.set_setting(f"skill:{name}", prev)
    store.event("system", "skill_rolled_back", {"skill": name, "version": prev})
    return prev


def share_as_template(permission_given, client_data_removed, independently_tested):
    """Gate for promoting a company's skill into the shared template. All three are required."""
    return bool(permission_given and client_data_removed and independently_tested)
