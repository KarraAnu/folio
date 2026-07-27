"""The folio page — one HTML shell used by BOTH the desktop app and the server.

It talks to whichever bridge exists: pywebview.api.* in the desktop app,
fetch('/api/...') in the browser. Same markup, same styling, so there is only
one UI to maintain (the v7 app-only/static split was a recurring tax).
"""

PAGE = r"""<!doctype html><html><head><meta charset=utf-8>
<meta name=viewport content="width=device-width,initial-scale=1"><title>folio</title><style>
:root{--bg:#0d1117;--panel:#161b22;--line:#30363d;--text:#e6edf3;--dim:#8b949e;
--green:#3fb950;--red:#f85149;--amber:#d29922;--accent:#2f81f7}
@media(prefers-color-scheme:light){:root{--bg:#fff;--panel:#f6f8fa;--line:#d0d7de;
--text:#1f2328;--dim:#656d76;--green:#1a7f37;--red:#cf222e;--amber:#9a6700;--accent:#0969da}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);
font:14px/1.5 -apple-system,'Segoe UI',sans-serif;padding:0 18px 28px}
header{position:sticky;top:0;background:var(--bg);padding:14px 0 0;z-index:5}
h1{font-size:19px;margin:0;display:inline-block}
h2{font-size:15px;margin:22px 0 8px}
.sub{color:var(--dim);font-size:12px}
.barrow{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
button{background:var(--accent);color:#fff;border:0;border-radius:6px;padding:6px 12px;
font-size:13px;cursor:pointer}
button.ghost{background:transparent;color:var(--text);border:1px solid var(--line)}
button:disabled{opacity:.5;cursor:default}
.tabs{display:flex;gap:2px;border-bottom:1px solid var(--line);margin-top:12px}
.tab{padding:8px 14px;cursor:pointer;font-size:13px;color:var(--dim);
border-bottom:2px solid transparent}
.tab.active{color:var(--text);border-bottom-color:var(--accent);font-weight:500}
.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;
padding:13px 15px;margin:10px 0}
.row{display:flex;gap:12px;flex-wrap:wrap}.row>.card{flex:1;min-width:180px;margin:0}
.big{font-size:25px;font-weight:600;line-height:1.2}
.g{color:var(--green)}.r{color:var(--red)}.a{color:var(--amber)}
table{border-collapse:collapse;width:100%;font-size:13px}
th,td{text-align:left;padding:5px 8px;border-bottom:1px solid var(--line)}
th{color:var(--dim);font-weight:500}
tr:hover td{background:var(--panel)}
.pill{font-size:11px;padding:1px 7px;border-radius:9px;background:var(--line);white-space:nowrap}
.avoid{color:var(--red)}.watch{color:var(--amber)}
#log{font:11px/1.45 ui-monospace,Menlo,monospace;color:var(--dim);white-space:pre-wrap;
max-height:190px;overflow:auto}
.empty{color:var(--dim);padding:14px;text-align:center}
</style></head><body>
<header>
 <div class=barrow>
  <h1>folio</h1>
  <button id=rebtn onclick="doRebalance(false)">Rebalance</button>
  <button class=ghost onclick="doRebalance(true)" title="no Claude quota">Rebalance (no LLM)</button>
  <button class=ghost onclick="load()">Refresh</button>
  <span class=sub id=hdr></span>
 </div>
 <details id=logwrap style="display:none"><summary class=sub>log</summary><div id=log></div></details>
 <div class=tabs>
  <div class="tab active" data-t=score>Scoreboard</div>
  <div class=tab data-t=book>Target book</div>
  <div class=tab data-t=holdings>Holdings</div>
 </div>
</header>
<div id=pane></div>
<script>
const HAS_PW = () => !!(window.pywebview && window.pywebview.api);
async function call(name, args){
  if (HAS_PW()) return await window.pywebview.api[name](...(args||[]));
  const r = await fetch('/api/'+name, {method:'POST', headers:{'Content-Type':'application/json'},
                                       body: JSON.stringify(args||[])});
  return await r.json();
}
let S={}, TAB='score';
const f=(v,d=1)=>v==null?'—':(v>0?'+':'')+Number(v).toFixed(d)+'%';
const cls=v=>v==null?'':v>=0?'g':'r';
const esc=s=>{const d=document.createElement('span');d.textContent=s??'';return d.innerHTML};
function logln(t){const l=document.getElementById('log');
  document.getElementById('logwrap').style.display='';l.textContent+=t+"\n";l.scrollTop=l.scrollHeight}

async function load(){
  document.getElementById('hdr').textContent='loading…';
  S = await call('get_state');
  document.getElementById('hdr').textContent =
    (S.book_asof? `book ${S.book_asof} · ${S.n_targets} names` : 'no rebalance yet');
  render();
}
function render(){
  document.querySelectorAll('.tab').forEach(t=>t.classList.toggle('active',t.dataset.t===TAB));
  document.getElementById('pane').innerHTML =
    TAB==='score'? viewScore() : TAB==='book'? viewBook() : viewHoldings();
}
document.querySelectorAll('.tab').forEach(t=>
  t.addEventListener('click',()=>{TAB=t.dataset.t;render()}));

function viewScore(){
  const e=S.eval||{};
  if(!e.periods) return '<div class="card empty">no evaluation yet — run a sync first</div>';
  let h=`<h2>Does this actually work?</h2><div class=row>
   <div class=card><div class=sub>vs SPY / period</div>
     <div class="big ${cls(e.avg_vs_spy)}">${f(e.avg_vs_spy,2)}</div>
     <div class=sub>p=${e.p_spy} · win ${Math.round(e.win_vs_spy)}%</div></div>
   <div class=card><div class=sub>vs RANDOM control</div>
     <div class="big ${cls(e.avg_vs_control)}">${f(e.avg_vs_control,2)}</div>
     <div class=sub>p=${e.p_control} — the honest test</div></div>
   <div class=card><div class=sub>annualized, net of costs</div>
     <div class="big ${cls(e.ann_net)}">${f(e.ann_net,1)}</div>
     <div class=sub>SPY ${f(e.ann_spy,1)} · gross ${f(e.ann_strategy,1)}</div></div>
   <div class=card><div class=sub>max drawdown</div>
     <div class="big r">${f(e.max_dd,1)}</div>
     <div class=sub>IR ${(e.ir||0).toFixed(2)} · turnover ${Math.round((e.turnover||0)*100)}%</div></div>
  </div>`;
  if(e.p_control>0.05) h+=`<div class=card style="border-color:var(--amber)">
    <b class=a>Not statistically significant.</b> <span class=sub>The edge over random
    selection is within noise (p=${e.p_control}). Treat the book as a hypothesis.</span></div>`;
  h+=`<div class=card><b>Read this before the numbers.</b><div class=sub style="margin-top:5px">
    The universe is today's ~1,100 largest US companies, so firms that went bankrupt are
    invisible. That inflates every long-only result here — the random control returned
    ${f(e.cum_control,0)} vs SPY ${f(e.cum_spy,0)}, and random picks should not keep pace
    with the index. The <b>vs-control</b> column is the only bias-controlled number.
    One 7-year window, one bear market, ~40 variants tested. Expect materially less live.
    </div></div>`;
  if(S.paper) h+=`<h2>Live paper book</h2><div class=card>since ${S.paper.since} ·
    ${S.paper.n} positions — strategy <b class="${cls(S.paper.strategy)}">${f(S.paper.strategy,2)}</b>
    vs SPY <b class="${cls(S.paper.spy)}">${f(S.paper.spy,2)}</b> →
    <b class="${cls(S.paper.excess)}">${f(S.paper.excess,2)}</b>
    <div class=sub style="margin-top:4px">The only bias-free evidence this system will produce.</div></div>`;
  return h;
}
function viewBook(){
  const t=S.targets||[];
  if(!t.length) return '<div class="card empty">no target book — hit Rebalance</div>';
  return `<h2>Target book <span class=sub>as of ${S.book_asof}</span></h2><div class=card>
   <table><tr><th>#</th><th>ticker</th><th>sleeve</th><th>sector</th><th>score</th>
   <th>mom</th><th>val</th><th>qual</th><th>gate</th></tr>`+
   t.map(x=>`<tr><td class=sub>${x.rank}</td><td><b>${esc(x.ticker)}</b></td>
     <td class=sub>${esc(x.sleeve)}</td><td class=sub>${esc((x.sector||'').slice(0,20))}</td>
     <td>${x.composite==null?'—':x.composite.toFixed(2)}</td>
     <td class=sub>${x.z.momentum??'—'}</td><td class=sub>${x.z.value??'—'}</td>
     <td class=sub>${x.z.quality??'—'}</td>
     <td class="${x.gate}">${x.gate}${x.gate_reason?` <span class=sub>${esc(x.gate_reason)}</span>`:''}</td>
     </tr>`).join('')+`</table></div>`;
}
function viewHoldings(){
  const c=S.concentration||{}, d=S.deltas||[];
  let h='';
  if(c.total){
    const top=c.names[0], warn=top[1]>0.25;
    h+=`<h2>Your book</h2><div class=card ${warn?'style="border-color:var(--red)"':''}>
      <div class=big>$${Math.round(c.total).toLocaleString()}</div>
      <div style="margin-top:6px">largest position
        <b class="${warn?'r':''}">${esc(top[0])} ${(top[1]*100).toFixed(0)}%</b>
        ${warn?'<span class="pill" style="background:var(--red);color:#fff">concentration risk</span>':''}</div>
      <div class=sub style="margin-top:6px">${c.sectors.slice(0,5).map(s=>`${esc(s[0])} ${(s[1]*100).toFixed(0)}%`).join(' · ')}</div>
      ${warn?`<div class=sub style="margin-top:8px">A single position at ${(top[1]*100).toFixed(0)}% dominates
        every other decision this tool makes. Worth conscious thought.</div>`:''}</div>`;
  } else h+='<div class="card empty">no holdings — run <code>folio import-holdings</code></div>';
  if(d.length) h+=`<h2>Changes vs target</h2><div class=card><table>
    <tr><th>action</th><th>ticker</th><th>target</th><th>current</th></tr>`+
    d.map(x=>`<tr><td>${x.action.toUpperCase()}</td><td>${esc(x.ticker)}</td>
      <td>${(x.target_w*100).toFixed(1)}%</td><td>${(x.current_w*100).toFixed(1)}%</td></tr>`).join('')+
    `</table><div class=sub style="margin-top:8px">Advisory only — folio never places orders.</div></div>`;
  return h;
}
async function doRebalance(noLLM){
  const b=document.getElementById('rebtn'); b.disabled=true; b.textContent='Working…';
  logln(noLLM? 'rebalancing (deterministic only)…' : 'rebalancing with LLM veto…');
  try{ const r=await call('rebalance',[!!noLLM]);
       logln(r && r.error ? ('error: '+r.error) : `saved rebalance #${r.id} — ${r.n} names`);
       await load(); TAB='book'; render(); }
  catch(e){ logln('error: '+e); }
  finally{ b.disabled=false; b.textContent='Rebalance'; }
}
function progress(line){ logln(line); }
load();
</script></body></html>"""
