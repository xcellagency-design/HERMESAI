"""Tool gateway. Permissions are enforced here, outside any model.

The acting company comes from the actor's membership in the control plane, never
from tool arguments or model output.
"""

ROLE_TOOLS = {
    "coordinator": {"lead_lookup"},
    "specialist": {"lead_lookup", "fetch_website", "search_records", "connector"},
    "reviewer": {"lead_lookup"},
    "solo": {"lead_lookup", "fetch_website", "search_records", "connector"},
}
# Note: no role has an outbox/send tool. Delivery is done by the engine after a human approval.


class ToolDenied(Exception):
    pass


class ToolGateway:
    def __init__(self, control, stores):
        self.control = control
        self.stores = stores  # callable cid -> CompanyStore

    def invoke(self, actor, tool, args):
        ms = self.control.membership(actor)
        if not ms:
            self.control.log_access(actor, None, f"tool:{tool}", False, "actor has no single company membership")
            raise ToolDenied("unknown actor")
        cid, role = ms["company_id"], ms["role"]
        store = self.stores(cid)

        def deny(reason):
            store.x("INSERT INTO tool_log(ts,actor,tool,allowed,reason) VALUES(?,?,?,0,?)",
                    (store.clock.now(), actor, tool, reason))
            self.control.log_access(actor, cid, f"tool:{tool}", False, reason)
            raise ToolDenied(reason)

        if tool not in ROLE_TOOLS.get(role, set()):
            deny(f"role '{role}' may not use '{tool}'")
        if tool == "connector":
            conn = self.control.connector(args.get("connector_id", ""))
            if not conn or conn["company_id"] != cid:
                deny("connector does not belong to the actor's company")  # checked before any execution
        store.x("INSERT INTO tool_log(ts,actor,tool,allowed,reason) VALUES(?,?,?,1,'')", (store.clock.now(), actor, tool))

        if tool == "lead_lookup":
            return store.lead(args["lead_id"])
        if tool == "fetch_website":
            lead = store.lead(args["lead_id"])
            return (lead or {}).get("site_text") or ""  # fixture content only; no network
        if tool == "search_records":
            return store.search(args["query"])
        if tool == "connector":
            self.control.x("UPDATE connectors SET executions=executions+1 WHERE id=?", (args["connector_id"],))
            return {"connector": args["connector_id"], "result": "simulated"}
