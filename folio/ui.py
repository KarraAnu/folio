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
  if(!r.ok) throw new Error('HTTP '+r.status);
  return await r.json();
}
/* pywebview injects window.pywebview.api asynchronously and fires
   `pywebviewready`. Calling load() at parse time raced that: HAS_PW() was
   false, we fell through to fetch(), and in the desktop app there is no server
   — so every tab rendered blank with no error. Wait for whichever bridge
   appears. */
function whenBridgeReady(cb){
  let done=false;
  const go=()=>{ if(!done){ done=true; cb(); } };
  if(HAS_PW()) return go();
  window.addEventListener('pywebviewready', go, {once:true});
  // browser has no such event; also covers the event having already fired
  let tries=0;
  const t=setInterval(()=>{ if(HAS_PW()||++tries>20){ clearInterval(t); go(); } },100);
}
let S={}, TAB='score';
const f=(v,d=1)=>v==null?'—':(v>0?'+':'')+Number(v).toFixed(d)+'%';
const cls=v=>v==null?'':v>=0?'g':'r';
const esc=s=>{const d=document.createElement('span');d.textContent=s??'';return d.innerHTML};

/* ---- tiny dependency-free SVG charts (work offline in the desktop app) ---- */
const C={strategy:'#2f81f7',control:'#8b949e',spy:'#d29922',pos:'#3fb950',neg:'#f85149'};
function lineChart(series, opts){
  // series: [{name, color, points:[{x:i, y:val}]}]
  const W=opts.w||860, H=opts.h||230, L=46, R=12, T=12, B=26;
  const all=series.flatMap(s=>s.points.map(p=>p.y));
  if(!all.length) return '';
  let lo=Math.min(...all), hi=Math.max(...all);
  if(opts.zero) lo=Math.min(lo,0);
  const pad=(hi-lo)*0.08||1; lo-=pad; hi+=pad;
  const n=Math.max(1,series[0].points.length-1);
  const X=i=>L+(W-L-R)*(i/n), Y=v=>T+(H-T-B)*(1-(v-lo)/(hi-lo));
  // NOTE: every attribute value MUST be quoted. `stroke-width=1/>` makes the
  // HTML parser read the value as "1/", the tag never self-closes, and the rest
  // of the chart ends up nested inside it (silently blank).
  const ticks=4, grid=[...Array(ticks+1)].map((_,k)=>{
    const v=lo+(hi-lo)*k/ticks, y=Y(v).toFixed(1);
    return `<line x1="${L}" x2="${W-R}" y1="${y}" y2="${y}" stroke="var(--line)" stroke-width="1"/>`+
           `<text x="${L-6}" y="${(Y(v)+4).toFixed(1)}" text-anchor="end" font-size="10"`+
           ` fill="var(--dim)">${opts.fmt?opts.fmt(v):Math.round(v)}</text>`}).join('');
  const paths=series.map(s=>{
    const d=s.points.map((p,i)=>`${i?'L':'M'}${X(i).toFixed(1)},${Y(p.y).toFixed(1)}`).join('');
    const area=(opts.area&&s.fill)?
      `<path d="${d}L${X(n).toFixed(1)},${Y(0).toFixed(1)}L${X(0).toFixed(1)},${Y(0).toFixed(1)}Z"`+
      ` fill="${s.color}" opacity="0.16"/>`:'';
    return area+`<path d="${d}" fill="none" stroke="${s.color}" stroke-width="${s.w||1.8}"`+
                ` stroke-linejoin="round"/>`}).join('');
  const lbl=(opts.labels||[]);
  const xlab=lbl.length?
    `<text x="${L}" y="${H-6}" font-size="10" fill="var(--dim)">${lbl[0]}</text>`+
    `<text x="${W-R}" y="${H-6}" text-anchor="end" font-size="10" fill="var(--dim)">${lbl[lbl.length-1]}</text>`:'';
  const legend=series.filter(s=>s.name).map((s,i)=>
    `<g transform="translate(${L+i*118},${T-2})">`+
    `<rect width="9" height="3" y="4" fill="${s.color}"/>`+
    `<text x="13" y="8" font-size="10.5" fill="var(--dim)">${s.name}</text></g>`).join('');
  return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;display:block;aspect-ratio:${W}/${H}" role="img">`+
         `${grid}${paths}${xlab}${legend}</svg>`;
}
function barChart(items, opts){
  // items: [{label, value}] horizontal bars
  const W=opts.w||860, rowH=opts.rowH||22, L=opts.labelW||74, R=54;
  const H=items.length*rowH+8;
  const mx=Math.max(...items.map(i=>Math.abs(i.value)),1e-9);
  return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;display:block;aspect-ratio:${W}/${H}">`+
   items.map((it,i)=>{
     const y=i*rowH+4, w=(W-L-R)*(Math.abs(it.value)/mx);
     const col=it.color||(it.value>=0?C.pos:C.neg);
     return `<text x="0" y="${y+13}" font-size="11.5" fill="var(--text)">${esc(it.label)}</text>`+
       `<rect x="${L}" y="${y+3}" width="${w.toFixed(1)}" height="${rowH-9}" rx="2"`+
       ` fill="${col}" opacity="0.85"/>`+
       `<text x="${(L+w+6).toFixed(1)}" y="${y+13}" font-size="11" fill="var(--dim)">`+
       `${opts.fmt?opts.fmt(it.value):it.value}</text>`;
   }).join('')+`</svg>`;
}
function sparkBars(vals, opts){
  const W=opts.w||860, H=opts.h||70, n=vals.length||1, bw=(W/n)*0.72;
  const mx=Math.max(...vals.map(Math.abs),1e-9), mid=H/2;
  return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;display:block;aspect-ratio:${W}/${H}">`+
   `<line x1="0" x2="${W}" y1="${mid}" y2="${mid}" stroke="var(--line)"/>`+
   vals.map((v,i)=>{
     const h=(mid-6)*(Math.abs(v)/mx), x=(W/n)*i+(W/n-bw)/2;
     return `<rect x="${x.toFixed(1)}" y="${(v>=0?mid-h:mid).toFixed(1)}" width="${bw.toFixed(1)}"`+
       ` height="${h.toFixed(1)}" fill="${v>=0?C.pos:C.neg}" opacity="0.8"/>`}).join('')+`</svg>`;
}
function logln(t){const l=document.getElementById('log');
  document.getElementById('logwrap').style.display='';l.textContent+=t+"\n";l.scrollTop=l.scrollHeight}

async function load(){
  document.getElementById('hdr').textContent='loading…';
  document.getElementById('pane').innerHTML =
    '<div class="card empty">loading — running the walk-forward evaluation…</div>';
  try{
    S = await call('get_state');
  }catch(err){
    document.getElementById('hdr').textContent='';
    document.getElementById('pane').innerHTML =
      `<div class=card style="border-color:var(--red)"><b class=r>Could not load data.</b>
       <div class=sub style="margin-top:6px">${esc(String(err))}</div>
       <div class=sub style="margin-top:6px">If the database is empty, run
       <code>folio sync</code> first, then <code>folio rebalance --no-llm</code>.</div></div>`;
    logln('load failed: '+err);
    return;
  }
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
  const cv=S.curve||[];
  if(cv.length>2){
    const mk=(k,name,color,w)=>({name,color,w,points:cv.map((r,i)=>({x:i,y:r[k]}))});
    h+=`<h2>Growth of 100 <span class=sub>non-overlapping 6-month holds, net of costs</span></h2>
     <div class=card>${lineChart(
        [mk('strategy','strategy',C.strategy,2.2),mk('control','random control',C.control,1.4),
         mk('spy','SPY',C.spy,1.4)],
        {h:250,fmt:v=>Math.round(v),labels:[cv[0].date,cv[cv.length-1].date]})}</div>
     <h2>Drawdown <span class=sub>peak-to-trough, strategy</span></h2>
     <div class=card>${lineChart(
        [{name:'',color:C.neg,fill:true,w:1.6,points:cv.map((r,i)=>({x:i,y:r.dd}))}],
        {h:150,zero:true,area:true,fmt:v=>Math.round(v)+'%',
         labels:[cv[0].date,cv[cv.length-1].date]})}
      <div class=sub>Worst ${f(e.max_dd,1)}. A drawdown of this size is the real cost of the
      strategy and it is not hypothetical.</div></div>`;
  }
  const pr=S.periods||[];
  if(pr.length>2){
    h+=`<h2>Per-period edge vs random control</h2><div class=card>
      ${sparkBars(pr.map(r=>r.vs_control==null?0:r.vs_control),{h:80})}
      <div class=sub>${pr.length} overlapping quarters · green = beat a random book of the
      same size that quarter. Win rate ${Math.round(e.win_vs_control)}%.</div></div>`;
  }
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
  // sector mix of the proposed book
  const bySec={}; t.forEach(x=>{const s=x.sector||'?'; bySec[s]=(bySec[s]||0)+1});
  const secBars=Object.entries(bySec).sort((a,b)=>b[1]-a[1])
    .map(([k,v])=>({label:k.slice(0,20),value:v,color:C.strategy}));
  // what is driving each pick: average factor z across the book
  const avg=k=>{const xs=t.map(x=>x.z[k]).filter(v=>v!=null);
                return xs.length? xs.reduce((a,b)=>a+b,0)/xs.length : 0};
  const drivers=[{label:'momentum',value:avg('momentum')},{label:'value',value:avg('value')},
                 {label:'quality',value:avg('quality')}];
  let h=`<h2>What the book is made of</h2><div class=row>
    <div class=card><div class=sub style="margin-bottom:6px">sector mix (names)</div>
      ${barChart(secBars,{rowH:20,labelW:120,fmt:v=>v})}</div>
    <div class=card><div class=sub style="margin-bottom:6px">average factor tilt (z)</div>
      ${barChart(drivers,{rowH:24,labelW:80,fmt:v=>v.toFixed(2)})}
      <div class=sub>Which factor is actually driving these picks.</div></div></div>`;
  // per-name composite
  h+=`<h2>Composite score by name</h2><div class=card>${barChart(
     t.slice(0,25).map(x=>({label:x.ticker,value:x.composite==null?0:x.composite,
       color:x.gate==='avoid'?C.neg:x.gate==='watch'?'#d29922':C.strategy})),
     {rowH:18,labelW:56,fmt:v=>v.toFixed(2)})}
     <div class=sub>red = gated out · amber = watch</div></div>`;
  return h+`<h2>Target book <span class=sub>as of ${S.book_asof}</span></h2><div class=card>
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
        every other decision this tool makes. Worth conscious thought.</div>`:''}</div>
      <div class=row>
       <div class=card><div class=sub style="margin-bottom:6px">position weights</div>
        ${barChart(c.names.slice(0,14).map(([t2,w])=>({label:t2,value:w*100,
           color:w>0.25?C.neg:C.strategy})),{rowH:19,labelW:60,fmt:v=>v.toFixed(1)+'%'})}</div>
       <div class=card><div class=sub style="margin-bottom:6px">sector exposure</div>
        ${barChart(c.sectors.slice(0,8).map(([s2,w])=>({label:s2.slice(0,18),value:w*100,
           color:w>0.5?C.neg:C.strategy})),{rowH:19,labelW:110,fmt:v=>v.toFixed(0)+'%'})}</div>
      </div>`;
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
window.addEventListener('error', e=>logln('js error: '+(e.message||e)));
whenBridgeReady(load);
</script></body></html>"""
