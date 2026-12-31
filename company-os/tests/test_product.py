"""Checks beyond the 12 scenarios: template onboarding, the HTTP boundary, authority and outcome totals."""
import json
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import HTTPServer

from cos_app import server
from cos_app.app import reset
from cos_app.control import AccessDenied


class Product(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="cos-prod-")
        self.app = reset(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_new_company_starts_from_template_without_data(self):
        self.app.intake("tok-north-manager", "north", "evt-n17", "017")
        with self.assertRaises(AccessDenied):
            self.app.new_company("tok-north-manager", "acme", "Acme Co")
        self.app.new_company("tok-hammad", "acme", "Acme Co")
        st = self.app.store("acme")
        for table in ("leads", "jobs", "drafts", "evidence", "corrections", "memory", "receipts"):
            self.assertEqual(st.count(table), 0, table)
        self.assertEqual(st.setting("skill:reporting"), 1)
        self.assertEqual(st.setting("manager"), "acme-manager")
        self.assertEqual(self.app.search("tok-acme-manager", "acme", "Jordan"), [])
        with self.assertRaises(AccessDenied):
            self.app.dashboard("tok-acme-manager", "north")

    def test_agents_and_authors_cannot_approve(self):
        app = self.app
        job = app.intake("tok-north-manager", "north", "evt-n17", "017")
        app.run("tok-north-manager", "north", job)
        draft = app.store("north").one("SELECT * FROM drafts")
        eng = app.engine("north")
        for agent in ("north-specialist", "north-reviewer", "north-coordinator"):
            with self.assertRaises(AccessDenied):
                eng.approve(app.control.member(agent), "owner", draft["id"])  # even with a forged role
        with self.assertRaises(AccessDenied):
            app.approve("tok-north-manager", "north", draft["id"])  # managers do not approve email
        with self.assertRaises(AccessDenied):
            app.approve("tok-harbor-ops", "north", draft["id"])  # another company's approver
        with self.assertRaises(AccessDenied):
            app.approve("no-such-token", "north", draft["id"])
        self.assertEqual(app.store("north").count("approvals"), 0)

    def test_inferred_outcomes_stay_out_of_confirmed_totals(self):
        app = self.app
        job = app.intake("tok-north-manager", "north", "evt-n17", "017")
        eng = app.engine("north")
        eng.record_outcome(job, "reply", True, "inbox fixture message 1")
        eng.record_outcome(job, "meeting_booked", False, "agent guess")
        counts = app.dashboard("tok-hammad", "north")["counts"]
        self.assertEqual((counts["outcomes_confirmed"], counts["outcomes_inferred_excluded"]), (1, 1))

    def test_http_api_enforces_the_same_boundary(self):
        server.APP = self.app
        httpd = HTTPServer(("127.0.0.1", 0), server.Handler)
        port = httpd.server_address[1]
        results = {}

        def client():
            def get(path, token):
                try:
                    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                            f"http://127.0.0.1:{port}{path}?token={token}", timeout=10) as r:
                        return r.status, r.read().decode()
                except urllib.error.HTTPError as e:
                    return e.code, e.read().decode()
            results["own"] = get("/api/companies/north/dashboard", "tok-north-manager")
            results["other"] = get("/api/companies/harbor/dashboard", "tok-north-manager")
            results["missing"] = get("/api/companies/nope/dashboard", "tok-north-manager")
            results["anon"] = get("/api/companies/north/dashboard", "")
            results["list"] = get("/api/companies", "tok-north-manager")
            results["owner_page"] = get("/", "tok-hammad")

        t = threading.Thread(target=client)
        t.start()
        for _ in range(6):
            httpd.handle_request()
        t.join()
        httpd.server_close()
        self.assertEqual(results["own"][0], 200)
        self.assertEqual(results["other"], results["missing"])  # same 404, existence not leaked
        self.assertEqual(results["other"][0], 404)
        self.assertEqual(results["anon"][0], 404)
        self.assertEqual([c["id"] for c in json.loads(results["list"][1])], ["north"])
        self.assertIn("North Agency", results["owner_page"][1])
        self.assertIn("Harbor Realty", results["owner_page"][1])


if __name__ == "__main__":
    unittest.main()
