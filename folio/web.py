"""One server, one UI. The scoreboard is the landing page — the system's own
track record confronts you before any recommendation does.

No pywebview, no static-export split: this runs on an always-on box and is
reachable from a phone over Tailscale.
"""
import json
from http.server import BaseHTTPRequestHandler, HTTPServer

from . import db as fdb
from . import evaluate, portfolio

PAGE = """<!doctype html><html><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1">
<title>folio</title><style>
:root{--bg:#0d1117;--panel:#161b22;--line:#30363d;--text:#e6edf3;--dim:#8b949e;
--green:#3fb950;--red:#f85149;--amber:#d29922}
@media(prefers-color-scheme:light){:root{--bg:#fff;--panel:#f6f8fa;--line:#d0d7de;
--text:#1f2328;--dim:#656d76;--green:#1a7f37;--red:#cf222e;--amber:#9a6700}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--text);
font:14px/1.5 -apple-system,'Segoe UI',sans-serif;padding:20px;max-width:1100px;margin:auto}
h1{font-size:20px;margin:0 0 2px}h2{font-size:15px;margin:24px 0 8px}
.sub{color:var(--dim);font-size:12px}.card{background:var(--panel);border:1px solid var(--line);
border-radius:10px;padding:14px 16px;margin:10px 0}
.big{font-size:26px;font-weight:600}.g{color:var(--green)}.r{color:var(--red)}.a{color:var(--amber)}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line)}
th{color:var(--dim);font-weight:500}
.row{display:flex;gap:14px;flex-wrap:wrap}.row>.card{flex:1;min-width:190px}
.pill{font-size:11px;padding:1px 8px;border-radius:10px;background:var(--line)}
.avoid{color:var(--red)}.watch{color:var(--amber)}
</style></head><body>
<h1>folio</h1><div class=sub id=asof>loading…</div>
<div id=app></div>
<script>
const f=(v,d=1)=>v==null?'—':(v>0?'+':'')+v.toFixed(d)+'%';
const cls=v=>v==null?'':v>=0?'g':'r';
fetch('/api/state').then(r=>r.json()).then(S=>{
 document.getElementById('asof').textContent =
   S.book_asof ? `target book as of ${S.book_asof} · ${S.n_targets} names` : 'no rebalance yet';
 let h='';
 const ev=S.eval||{};
 h+=`<h2>Track record — is this actually working?</h2><div class=row>
  <div class=card><div class=sub>vs SPY / period</div>
    <div class="big ${cls(ev.avg_vs_spy)}">${f(ev.avg_vs_spy,2)}</div>
    <div class=sub>p=${ev.p_spy??'—'} · ${ev.periods??0} quarters</div></div>
  <div class=card><div class=sub>vs RANDOM control</div>
    <div class="big ${cls(ev.avg_vs_control)}">${f(ev.avg_vs_control,2)}</div>
    <div class=sub>p=${ev.p_control??'—'} — the honest test</div></div>
  <div class=card><div class=sub>max drawdown</div>
    <div class="big r">${f(ev.max_dd,1)}</div><div class=sub>IR ${(ev.ir??0).toFixed(2)}</div></div>
 </div>`;
 if(ev.avg_vs_control!=null && ev.p_control>0.05)
   h+=`<div class=card style="border-color:var(--amber)"><b class=a>Not yet significant.</b>
       <span class=sub>Edge over random selection is within noise (p=${ev.p_control}).
       Treat the book as a hypothesis, not a recommendation.</span></div>`;
 if(S.paper) h+=`<div class=card><b>Live paper book</b> since ${S.paper.since}:
   <span class="${cls(S.paper.strategy)}">${f(S.paper.strategy,2)}</span> vs SPY
   <span class="${cls(S.paper.spy)}">${f(S.paper.spy,2)}</span> →
   <b class="${cls(S.paper.excess)}">${f(S.paper.excess,2)}</b> <span class=sub>(${S.paper.n} positions)</span></div>`;
 if(S.concentration && S.concentration.total){
   const c=S.concentration, top=c.names[0];
   const warn = top[1]>0.25;
   h+=`<h2>Your book</h2><div class="card" ${warn?'style="border-color:var(--red)"':''}>
     <div>total $${Math.round(c.total).toLocaleString()} ·
     largest position <b class="${warn?'r':''}">${top[0]} ${(top[1]*100).toFixed(0)}%</b>
     ${warn?'<span class=pill style="background:var(--red);color:#fff">concentration risk</span>':''}</div>
     <div class=sub style="margin-top:6px">${c.sectors.slice(0,5).map(s=>`${s[0]} ${(s[1]*100).toFixed(0)}%`).join(' · ')}</div></div>`;
 }
 if(S.deltas&&S.deltas.length){
   h+=`<h2>Changes vs your holdings</h2><div class=card><table><tr><th>action</th><th>ticker</th>
     <th>target</th><th>current</th><th>sleeve</th></tr>`+
     S.deltas.map(d=>`<tr><td>${d.action.toUpperCase()}</td><td>${d.ticker}</td>
       <td>${(d.target_w*100).toFixed(1)}%</td><td>${(d.current_w*100).toFixed(1)}%</td>
       <td class=sub>${d.sleeve}</td></tr>`).join('')+`</table>
     <div class=sub style="margin-top:8px">Advisory only — folio never places orders.</div></div>`;
 }
 if(S.targets&&S.targets.length){
   h+=`<h2>Target book</h2><div class=card><table><tr><th>#</th><th>ticker</th><th>sleeve</th>
     <th>sector</th><th>score</th><th>mom</th><th>val</th><th>qual</th><th>gate</th></tr>`+
     S.targets.map(t=>`<tr><td>${t.rank}</td><td><b>${t.ticker}</b></td>
       <td class=sub>${t.sleeve}</td><td class=sub>${(t.sector||'').slice(0,18)}</td>
       <td>${t.composite==null?'—':t.composite.toFixed(2)}</td>
       <td class=sub>${t.z.momentum??'—'}</td><td class=sub>${t.z.value??'—'}</td>
       <td class=sub>${t.z.quality??'—'}</td>
       <td class="${t.gate}">${t.gate}${t.gate_reason?` <span class=sub>${t.gate_reason}</span>`:''}</td>
       </tr>`).join('')+`</table></div>`;
 }
 document.getElementById('app').innerHTML=h;
});
</script></body></html>"""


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
    except Exception:
        pass
    return out


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.startswith("/api/state"):
            conn = fdb.connect()
            try:
                body = json.dumps(build_state(conn), default=str).encode()
            finally:
                conn.close()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
        else:
            body = PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def serve(host="0.0.0.0", port=8808):
    print(f"folio → http://localhost:{port}  (bind {host})")
    HTTPServer((host, port), Handler).serve_forever()
