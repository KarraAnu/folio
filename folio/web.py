"""One server, one UI. The scoreboard is the landing page — the system's own
track record confronts you before any recommendation does.

No pywebview, no static-export split: this runs on an always-on box and is
reachable from a phone over Tailscale.
"""
import json
from http.server import BaseHTTPRequestHandler, HTTPServer

from . import db as fdb
from . import evaluate, portfolio
from .ui import PAGE

def build_state(conn) -> dict:
    from .data import Panel
    p = Panel(conn)
    row = fdb.latest_rebalance(conn)
    out = {"book_asof": row["asof"] if row else None, "n_targets": 0,
           "targets": [], "deltas": [], "eval": {}, "paper": None}
    holds = fdb.get_holdings(conn)
    last = p.calendar[-1] if p.calendar else None
    if row:
        tgt = fdb.get_targets(conn, row["id"])
        out["n_targets"] = len(tgt)
        out["targets"] = [{k: t[k] for k in
                           ("rank", "ticker", "sleeve", "composite", "gate", "gate_reason")}
                          | {"z": t["z"], "sector": p.sector.get(t["ticker"], "")}
                          for t in tgt]
        px = {t: p.price(t, last, "last")
              for t in {r["ticker"] for r in tgt} | {h["ticker"] for h in holds}}
        px = {k: v for k, v in px.items() if v}
        out["deltas"] = portfolio.deltas(tgt, holds, px)
        out["concentration"] = portfolio.concentration(holds, px, p.sector)
        try:
            out["paper"] = evaluate.mark_paper(conn, p, last)
        except Exception:
            pass
    try:
        rows = evaluate.backtest(p, progress=lambda *_: None)
        s = evaluate.summarize(rows)
        if s.get("periods"):
            s["p_control"] = evaluate.permutation_p(rows, "vs_control")
            s["p_spy"] = evaluate.permutation_p(rows, "vs_spy")
            out["eval"] = s
            out["curve"] = evaluate.curves(rows)
            out["periods"] = [{"date": r["date"], "vs_control": r["vs_control"],
                               "vs_spy": r["vs_spy"]} for r in rows]
    except Exception:
        pass
    return out


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, body: bytes, ctype: str):
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/api/"):
            return self.do_POST()
        self._send(PAGE.encode(), "text/html; charset=utf-8")

    def do_POST(self):
        """Mirror the pywebview bridge: /api/<method> with a JSON arg list."""
        name = self.path.split("?")[0].rsplit("/", 1)[-1]
        n = int(self.headers.get("Content-Length") or 0)
        try:
            args = json.loads(self.rfile.read(n) or b"[]") if n else []
        except Exception:
            args = []
        from .app import Api
        api = Api()
        fn = getattr(api, name, None)
        if not callable(fn) or name.startswith("_"):
            self._send(json.dumps({"error": f"no method {name}"}).encode(),
                       "application/json")
            return
        try:
            out = fn(*args)
        except Exception as e:  # noqa: BLE001
            out = {"error": str(e)}
        self._send(json.dumps(out, default=str).encode(), "application/json")


def serve(host="0.0.0.0", port=8808):
    print(f"folio → http://localhost:{port}  (bind {host})")
    HTTPServer((host, port), Handler).serve_forever()
