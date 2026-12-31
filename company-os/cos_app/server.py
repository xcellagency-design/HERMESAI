"""Local owner dashboard and JSON API. Binds to 127.0.0.1 only."""
import html
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

from .app import App
from .clock import RealClock
from .control import AccessDenied

APP = None


def page(app, token):
    rows = []
    for c in app.companies(token):
        d = app.dashboard(token, c["id"])
        def table(items):
            if not items:
                return "<p class=none>none</p>"
            keys = list(items[0])
            head = "".join(f"<th>{html.escape(k)}</th>" for k in keys)
            body = "".join("<tr>" + "".join(f"<td>{html.escape(str(i[k]))}</td>" for k in keys) + "</tr>" for i in items)
            return f"<div class=scroll><table><tr>{head}</tr>{body}</table></div>"
        n, cost = d["counts"], d["costs"]
        rows.append(f"""<section><h2>{html.escape(c['name'])}</h2>
<p class=stats>Drafts <b>{n['drafts']}</b> · Approved <b>{n['approved']}</b> · Sent (receipts) <b>{n['sent_confirmed_by_receipt']}</b>
 · Confirmed outcomes <b>{n['outcomes_confirmed']}</b> · Model calls <b>{cost['calls']}</b> ({cost['failed']} failed)
 · Tokens <b>{cost['t_in'] + cost['t_out']}</b> · Spend <b>${cost['usd']:.2f}</b> · Paid calls <b>{cost['paid_calls']}</b></p>
<h3>Decisions needed</h3>{table(d['decisions'])}<h3>Queue</h3>{table(d['queue'])}<h3>Overdue</h3>{table(d['overdue'])}
<h3>Escalations</h3>{table(d['escalations'])}<h3>Evidence</h3>{table(d['evidence'])}</section>""")
    return f"""<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>Company OS pilot</title><style>
body{{font:15px/1.5 system-ui,sans-serif;margin:0;padding:24px;background:#f6f7f9;color:#1c2330}}
h1{{font-size:20px}}h2{{font-size:17px;margin:0 0 4px}}h3{{font-size:13px;text-transform:uppercase;letter-spacing:.04em;color:#5a6577;margin:16px 0 6px}}
section{{background:#fff;border:1px solid #dfe3ea;border-radius:8px;padding:16px 20px;margin:0 0 20px}}
.scroll{{overflow-x:auto}}table{{border-collapse:collapse;width:100%;font-size:13px}}
th,td{{text-align:left;padding:5px 10px 5px 0;border-bottom:1px solid #eceff3;vertical-align:top}}th{{color:#5a6577;font-weight:600}}
.none{{color:#8a94a6;margin:0}}.stats{{color:#3b4658}}.banner{{color:#7a4b00;background:#fff4d6;border:1px solid #f0d58a;border-radius:6px;padding:8px 12px}}
</style><h1>Company OS pilot — owner view</h1>
<p class=banner>Synthetic data only. No real messages, payments or accounts. Outbox is simulated.</p>{''.join(rows)}"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype="application/json"):
        data = body.encode() if isinstance(body, str) else json.dumps(body, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _handle(self, method):
        url = urlparse(self.path)
        qs = {k: v[0] for k, v in parse_qs(url.query).items()}
        token = qs.get("token") or self.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        parts = [p for p in url.path.split("/") if p]
        body = {}
        if method == "POST":
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        try:
            if not parts:
                return self._send(200, page(APP, token), "text/html")
            if parts[:2] == ["api", "companies"] and len(parts) == 2:
                return self._send(200, APP.companies(token))
            if parts[:2] == ["api", "companies"] and len(parts) >= 4:
                cid, what = parts[2], parts[3]
                if method == "GET" and what == "dashboard":
                    return self._send(200, APP.dashboard(token, cid))
                if method == "GET" and what == "leads":
                    return self._send(200, APP.lead(token, cid, parts[4]))
                if method == "GET" and what == "search":
                    return self._send(200, APP.search(token, cid, qs.get("q", "")))
                if method == "POST" and what == "events":
                    job = APP.intake(token, cid, body["source_event"], body["lead_id"])
                    return self._send(200, APP.run(token, cid, job))
                if method == "POST" and what == "drafts":
                    APP.approve(token, cid, parts[4], body.get("approve", True))
                    job = APP.store(cid).one("SELECT job_id FROM drafts WHERE id=?", (parts[4],))["job_id"]
                    return self._send(200, APP.run(token, cid, job))
            if method == "POST" and parts == ["api", "tick"]:
                APP.session(token)
                APP.tick()
                return self._send(200, {"ok": True})
            self._send(404, {"error": "not found"})
        except AccessDenied:
            self._send(404, {"error": "not found"})
        except (KeyError, IndexError, ValueError) as exc:
            self._send(400, {"error": f"bad request: {exc}"})

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")


def main():
    global APP
    APP = App(clock=RealClock())
    port = int(os.environ.get("COS_PORT", "8787"))
    print(f"Company OS pilot on http://127.0.0.1:{port}/?token=tok-hammad  (synthetic data; Ctrl-C to stop)")
    HTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
