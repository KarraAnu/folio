"""The dashboard UI. One HTML page with a shared `render(data)` used two ways:

- desktop app (scanner/app.py): baked data is null, so the page fetches live from
  SQLite via the pywebview JS bridge and the header controls (Run Scan / Refresh)
  are active.
- static export (`scanner dashboard`): data is baked in, controls hidden — a
  self-contained file that opens in any browser (offline fallback).
"""
import json

from .config import REPORTS_DIR

TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>Media Stock Scanner</title>
<style>
  :root { --bg:#11151c; --panel:#1a212c; --panel2:#0c1017; --text:#dde4ee;
          --dim:#8b96a8; --line:#232c3a; --line2:#2b3546; --accent:#5eb0ff;
          --oninvert:#08121f; --green:#4ade80; --amber:#fbbf24; --red:#f87171;
          --zebra:rgba(255,255,255,.02); --hover:#202938; }
  @media (prefers-color-scheme: light) {
    :root { --bg:#f6f8fa; --panel:#ffffff; --panel2:#eef1f5; --text:#1f2937;
            --dim:#6b7280; --line:#e2e6ec; --line2:#d4dae2; --accent:#2563eb;
            --oninvert:#ffffff; --green:#15803d; --amber:#b45309; --red:#dc2626;
            --zebra:rgba(0,0,0,.02); --hover:#eef4ff; }
    .ch-pead { background:#E1F5EE; color:#085041; }
    .ch-revisions { background:#EEEDFE; color:#3C3489; }
    .ch-screen { background:#E6F1FB; color:#0C447C; }
    .ch-insider { background:#FAECE7; color:#712B13; }
    .ch-media { background:#FBEAF0; color:#72243E; }
    .ch-manual { background:#F0F0F0; color:#374151; }
  }
  body { background:var(--bg); color:var(--text); font:14px/1.5 -apple-system,
         "Segoe UI", sans-serif; margin:0; padding:0 32px 32px; }
  header { position:sticky; top:0; background:var(--bg); padding:14px 0 0;
           border-bottom:1px solid var(--line); z-index:5; }
  .barrow { display:flex; align-items:center; gap:12px; flex-wrap:wrap; }
  h1 { font-size:19px; margin:0; flex:0 0 auto; }
  h2 { font-size:14px; color:var(--dim); margin:30px 0 10px; text-transform:uppercase;
       letter-spacing:.08em; }
  .sub { color:var(--dim); font-size:12px; }
  button { background:var(--accent); color:var(--oninvert); border:none; border-radius:6px;
           padding:7px 14px; font-size:13px; font-weight:600; cursor:pointer;
           transition:filter .15s; }
  button:hover:not(:disabled) { filter:brightness(1.12); }
  button.ghost { background:var(--panel); color:var(--text); border:1px solid var(--line2); }
  button.danger { background:var(--red); color:var(--oninvert); }
  button:disabled { opacity:.5; cursor:default; }
  input, select { background:var(--panel); color:var(--text); border:1px solid var(--line2);
        border-radius:6px; padding:6px 10px; font-size:13px; }
  input:focus, select:focus { outline:1px solid var(--accent); }
  #logwrap { margin:8px 0 0; }
  #logwrap summary { color:var(--dim); font-size:11px; cursor:pointer; user-select:none; }
  #log { background:var(--panel2); border:1px solid var(--line); border-radius:6px;
         font:11px/1.5 ui-monospace,monospace; color:var(--dim); padding:8px 10px;
         margin-top:6px; max-height:160px; overflow:auto; white-space:pre-wrap; }
  #stages { display:none; gap:6px; margin-top:8px; align-items:center; flex-wrap:wrap; }
  .stg { font-size:11px; color:var(--dim); padding:3px 9px; border-radius:10px;
         background:var(--panel); border:1px solid var(--line2); white-space:nowrap; }
  .stg.active { color:var(--oninvert); background:var(--accent); border-color:var(--accent);
                font-weight:600; animation:pulse 1.2s ease-in-out infinite; }
  .stg.done { color:var(--green); border-color:var(--green); opacity:.75; }
  @keyframes pulse { 50% { opacity:.55; } }
  .tabs { display:flex; gap:4px; margin-top:10px; }
  .tab { padding:7px 14px; border-radius:8px 8px 0 0; color:var(--dim); cursor:pointer;
         font-size:13px; border:1px solid transparent; border-bottom:none; }
  .tab:hover { color:var(--text); }
  .tab.active { color:var(--text); background:var(--panel); border-color:var(--line);
                font-weight:600; }
  table { border-collapse:collapse; width:100%; background:var(--panel);
          border-radius:8px; overflow:hidden; border:1px solid var(--line); }
  th, td { text-align:left; padding:8px 12px; border-bottom:1px solid var(--line);
           vertical-align:top; }
  th { color:var(--dim); font-weight:600; cursor:pointer; user-select:none;
       white-space:nowrap; background:var(--panel2); }
  tbody tr:nth-child(even) td { background:var(--zebra); }
  tbody tr:hover td { background:var(--hover); }
  a.tick { font-weight:700; color:var(--accent); white-space:nowrap; text-decoration:none; }
  a.tick:hover { text-decoration:underline; }
  .score { font-weight:700; }
  .new { color:var(--green); font-weight:600; }
  .flag { color:var(--amber); font-size:12px; }
  .thesis { color:var(--dim); font-size:13px; max-width:680px; }
  .bar { display:inline-block; height:10px; background:var(--accent);
         border-radius:3px; margin-right:8px; vertical-align:middle; }
  a { color:var(--accent); text-decoration:none; }
  details summary { cursor:pointer; color:var(--accent); font-size:12px; }
  td details[open] { background:var(--panel2); border:1px solid var(--line);
                     border-radius:8px; padding:8px 10px; margin:2px 0; }
  td details[open] > div { margin:5px 0; }
  .evidence a { display:block; font-size:12px; color:var(--dim); }
  #watchlist { background:var(--panel); border:1px solid var(--line); border-radius:8px;
               padding:10px 14px; font-size:14px; }
  .empty { color:var(--dim); font-size:13px; padding:14px; }
  a.doss { font-size:11px; color:var(--dim); text-decoration:none; margin-left:4px;
           border:1px solid var(--line2); border-radius:4px; padding:0 4px; }
  a.doss:hover { color:var(--accent); border-color:var(--accent); }
  #dossier-overlay { display:none; position:fixed; inset:0; background:rgba(0,0,0,.55);
                     z-index:50; }
  #dossier-box { position:fixed; top:6vh; left:50%; transform:translateX(-50%);
                 width:min(760px, 92vw); max-height:84vh; overflow:auto; z-index:51;
                 background:var(--bg); border:1px solid var(--line2); border-radius:12px;
                 padding:18px 22px; box-shadow:0 12px 40px rgba(0,0,0,.5); }
  #dossier-box h3 { margin:16px 0 6px; font-size:13px; color:var(--dim);
                    text-transform:uppercase; letter-spacing:.06em; }
  .dj { border-left:3px solid var(--line2); padding:4px 10px; margin:6px 0; }
  .ch { display:inline-block; font-size:11px; padding:1px 8px; border-radius:10px;
        white-space:nowrap; }
  .ch-pead { background:#085041; color:#9FE1CB; }
  .ch-revisions { background:#3C3489; color:#CECBF6; }
  .ch-screen { background:#0C447C; color:#B5D4F4; }
  .ch-insider { background:#712B13; color:#F5C4B3; }
  .ch-media { background:#72243E; color:#F4C0D1; }
  .ch-manual { background:#374151; color:#D1D5DB; }
  .dj.supported { border-color:var(--green); }
  .dj.mixed { border-color:var(--amber); }
  .dj.contradicted { border-color:var(--red); }
</style>
</head>
<body>
<header>
  <div class="barrow">
    <h1>Media Stock Scanner</h1>
    <button id="judgebtn" onclick="judgePending()">Judge pending</button>
    <button id="sweepbtn" class="ghost" onclick="sweepNow()">Sweep now</button>
    <input id="manual-tickers" placeholder="MU, PLTR…" size="14"
           title="Judge these tickers directly (channel=manual) — spends Claude quota">
    <button class="ghost" onclick="judgeManual()">Analyze</button>
    <button id="abortbtn" class="danger" style="display:none" onclick="abortRun()">Abort</button>
    <button class="ghost" onclick="refresh()">Refresh</button>
    <span class="sub" id="runinfo"></span>
  </div>
  <div id="stages"></div>
  <details id="logwrap" style="display:none"><summary>scan log</summary>
    <div id="log"></div>
  </details>
  <div class="tabs">
    <div class="tab active" data-tab="themes">Themes</div>
    <div class="tab" data-tab="pending">Pending</div>
    <div class="tab" data-tab="candidates">Judged</div>
    <div class="tab" data-tab="leaderboard">Leaderboard</div>
    <div class="tab" data-tab="insider">Insider</div>
    <div class="tab" data-tab="holdings">Holdings</div>
  </div>
</header>

<div id="tab-themes">
  <p class="sub" style="margin:14px 0 10px">Investable <b>sets</b>, not a flat pile — each
    theme is a bounded group compared within itself, with its best fresh judged name as the
    live tip. Add names by hand, let the <b>finder</b> scan for members, then <b>judge the
    whole set</b>. Drift is vs SPY since judged (raw in parens).</p>
  <div class="barrow" style="margin:0 0 12px">
    <input id="nt-name" placeholder="new theme name" size="20">
    <input id="nt-desc" placeholder="what it is (thesis)" size="34">
    <button class="ghost" onclick="createTheme()">+ Add theme</button>
    <span id="themes-priced" class="sub"></span>
  </div>
  <div id="themes-list"></div>
  <div id="themes-suggested" style="margin-top:18px"></div>
</div>

<div id="tab-pending" style="display:none">
  <p class="sub" style="margin:14px 0 10px">What the channels surfaced, waiting for judgment.
    Sweeps are deterministic and free; <b>Judge pending</b> spends Claude quota on the best of
    the pool (channel floor slots + per-channel rank).</p>
  <table id="pend">
    <thead><tr>
      <th>Ticker</th>
      <th title="Which discovery channel surfaced it">Channel</th>
      <th>Why it surfaced</th>
      <th title="Deterministic score — comparable within a channel only">Score</th>
      <th title="How many sweeps this signal has fired · arrow = score trend since first firing">Fires</th>
      <th title="Days since first surfaced">Age</th>
    </tr></thead>
    <tbody></tbody>
  </table>
</div>

<div id="tab-candidates" style="display:none">
  <div id="watchlist" style="display:none;margin:14px 0 0"></div>
  <div style="margin:16px 0 10px">
    <input id="q" placeholder="filter ticker / theme / thesis..." size="34">
    <select id="runsel"></select>
    <span id="vetnote" class="flag" style="display:none"></span>
    <span id="engnote" class="sub" style="display:none"></span>
  </div>
  <table id="cands">
    <thead><tr>
      <th data-k="ticker" title="Click to open the Yahoo Finance chart">Ticker</th>
      <th data-k="channel" title="Discovery channel">Channel</th>
      <th data-k="company">Company</th>
      <th data-k="theme">Theme</th>
      <th data-k="rank" title="Judge's final risk-adjusted conviction, 0-10 — after vetting the numbers. This is the ranking.">Judge&nbsp;score</th>
      <th data-k="verdict" title="Bull/bear/judge verdict">Verdict</th>
      <th data-k="priced_in" title="Judge's call on how much of the thesis the market has already paid for">Priced&nbsp;in</th>
      <th data-k="composite" title="Initial media-conviction score from the discovery pass, 0-10">Media&nbsp;score</th>
      <th data-k="novelty" title="Media pass: how early / underappreciated (1-10)">Novelty</th>
      <th data-k="demand" title="Media pass: strength of demand evidence (1-10)">Demand</th>
      <th data-k="upside" title="Media pass: potential magnitude (1-10)">Upside</th>
      <th>Details</th>
    </tr></thead>
    <tbody></tbody>
  </table>

  <h2>Runs</h2>
  <table id="runs"><thead><tr>
    <th>Run</th><th>Date (UTC)</th><th>Status</th><th>Items</th><th>New</th><th>Shortlist</th><th>Candidates</th>
  </tr></thead><tbody></tbody></table>
</div>

<div id="tab-leaderboard" style="display:none">
  <p class="sub" style="margin:14px 0 6px">Standing verdicts with <b>live drift vs SPY</b>: each
    score shows how the stock has done <b>against the market</b> since it was judged — so a name
    that only fell because the whole tape fell reads flat, not red (raw move in parentheses). A
    name that has moved a lot (⟳) has outrun its verdict — re-judge it (Analyze box) to refresh.
    Prices refresh free on every sweep.</p>
  <div style="margin:0 0 10px" class="sub">
    <button class="ghost" onclick="refreshPrices()">↻ Refresh prices</button>
    <span id="prices-at"></span> &nbsp;·&nbsp;
    <label><input type="checkbox" id="lb-drift" checked onchange="renderLeaderboard()">
      flag names that drifted &gt;<span id="lb-thr">8</span>%</label>
    &nbsp; <label><input type="checkbox" id="lb-recent" onchange="renderLeaderboard()">
      hide judged &gt;14d ago</label>
    <span id="lb-count"></span>
  </div>
  <div id="chperf" style="display:none;margin:0 0 12px"></div>
  <table id="lb">
    <thead><tr>
      <th data-lk="ticker">Ticker</th>
      <th data-lk="latest_channel" title="Channels that surfaced it (latest first)">Channel</th>
      <th data-lk="latest" title="Judge's latest conviction score">Latest&nbsp;judge</th>
      <th data-lk="judged" title="How long ago it was judged">Age</th>
      <th data-lk="drift" title="Price move vs SPY since it was judged — strips out the market, so this is real over/under-performance. Raw move in parentheses.">Since&nbsp;judged<br><span class="sub">vs SPY</span></th>
      <th data-lk="verdict">Verdict</th>
      <th data-lk="priced_in" title="Judge's latest call: how much the market already paid for the thesis">Priced&nbsp;in</th>
      <th data-lk="p_beat" title="Judge's latest P(beats SPY over 3m)">P(beat)</th>
      <th data-lk="best" title="Best judge score ever">Best</th>
      <th data-lk="seen" title="Distinct runs this ticker was flagged in">Seen</th>
      <th title="Judge score across runs, oldest to newest">Trajectory</th>
      <th data-lk="ret_2w" title="Return 2 weeks after first flag">2w</th>
      <th data-lk="ret_1m" title="Return 1 month after first flag">1m</th>
      <th data-lk="ret_3m" title="Return 3 months after first flag">3m</th>
      <th>Latest theme</th>
    </tr></thead>
    <tbody></tbody>
  </table>
</div>

<div id="tab-insider" style="display:none">
  <div class="barrow" style="margin:16px 0 6px">
    <button id="insbtn" onclick="scanInsider()">Scan insider activity</button>
    <span class="sub">stocks surfaced ONLY by insider buys (Form 4, ≤2-day lag) or congress
      disclosures (30–45 days late by law) · top names judged against fresh numbers</span>
  </div>
  <table id="ins">
    <thead><tr>
      <th>Ticker</th>
      <th title="insider = Form 4 filings; congress = STOCK Act disclosures">Source</th>
      <th title="Who bought, total dollars, transaction window">Activity</th>
      <th title="How stale the information is when it becomes public">Lag</th>
      <th title="Deterministic activity score (buyers, roles, dollars)">Activity&nbsp;score</th>
      <th title="Judge conviction after checking the numbers (top names only)">Judge</th>
      <th>Verdict</th>
      <th>Details</th>
    </tr></thead>
    <tbody></tbody>
  </table>
</div>

<div id="tab-holdings" style="display:none">
  <div class="barrow" style="margin:16px 0 6px">
    <button id="evalbtn" onclick="evaluateHoldings()">Evaluate holdings</button>
    <span class="sub" id="bookinfo"></span>
  </div>
  <table id="holdings">
    <thead><tr>
      <th>Ticker</th><th>Qty</th><th>Cost basis $</th>
      <th title="Position value now at the latest refreshed price">Value now</th>
      <th title="Gain/loss on your cost basis (raw)">P/L</th>
      <th title="P/L minus SPY over the same window (since you added it) — strips out the market">vs SPY</th>
      <th>Call</th><th>Score</th><th>Details</th><th></th>
    </tr></thead>
    <tbody></tbody>
  </table>
  <div class="barrow" style="margin-top:12px">
    <input id="ht" placeholder="ticker" size="6">
    <input id="hq" placeholder="qty" size="8">
    <input id="hc" placeholder="cost basis" size="10">
    <button class="ghost" onclick="addHolding()">Add / update</button>
    <span class="sub">or paste rows (TICKER qty cost) →</span>
    <input id="hpaste" placeholder="BWXT 0.84 159.99" size="24">
    <button class="ghost" onclick="importHoldings()">Import</button>
  </div>
</div>

<div id="dossier-overlay" onclick="closeDossier()">
  <div id="dossier-box" onclick="event.stopPropagation()"></div>
</div>

<script>
const BAKED = __DATA__;              // null in the app (fetch live), data in static export
const APP = !!window.pywebview || BAKED === null;
let DATA = null, sortKey = "rank", sortDir = -1;
const VERDICT_BADGE = {supported: "✅", mixed: "🟡", contradicted: "❌"};
const VERDICT_RANK = {supported: 3, mixed: 2, contradicted: 1};
// judge score if the vet pass ran, else the media score — the effective ranking
function rankScore(c) { return c.vet_score != null ? c.vet_score : (c.composite ?? 0); }
function sortVal(c, k) {
  if (k === "rank") return rankScore(c);
  if (k === "verdict") return VERDICT_RANK[c.vet_verdict] ?? 0;
  if (k === "priced_in") return {low: 3, partial: 2, high: 1}[c.vet_priced_in] ?? 0;
  return c[k];
}

function esc(s) { const d = document.createElement("span"); d.textContent = s ?? ""; return d.innerHTML; }
function yahoo(t) { return "https://finance.yahoo.com/quote/" + encodeURIComponent(t); }
function openUrl(u) {  // system browser via the bridge in-app; normal link in static export
  if (window.pywebview) { pywebview.api.open_url(u); return false; }
  return true;
}
function tickerLink(t) {
  const u = yahoo(t);
  return `<a class="tick" href="${u}" target="_blank" onclick="return openUrl('${u}')">${esc(t)}</a>`;
}
function chBadge(ch) {
  ch = ch || "media";
  return `<span class="ch ch-${esc(ch)}">${esc(ch)}</span>`;
}
// absolute report date -> live countdown (stored dates stay correct however
// stale the last run is; the viewer's clock does the math)
function earnBadge(t) {
  const d = (DATA.earnings || {})[t];
  if (!d) return "";
  const days = Math.round((Date.parse(d) - Date.now()) / 864e5);
  if (days < 0) return "";
  const when = days === 0 ? "today" : days === 1 ? "tmrw" : `${days}d`;
  return ` <span class="${days <= 3 ? "flag" : "sub"}" title="scheduled earnings ${d}">📅${when}</span>`;
}
// how much of the thesis the market already paid for (judge's committed call)
function piBadge(pi) {
  if (!pi) return "—";
  const cls = pi === "low" ? "new" : pi === "high" ? "flag" : "sub";
  const dot = pi === "low" ? "🟢" : pi === "high" ? "🔴" : "🟡";
  return `<span class="${cls}">${dot} ${esc(pi)}</span>`;
}
// ticker + dossier affordance — the entity-centric history view (app only)
function tickerCell(t) {
  return tickerLink(t) + (window.pywebview
    ? ` <a class="doss" href="#" title="full history: judgments, signals, insider activity"
         onclick="openDossier('${esc(t)}');return false">≡</a>` : "");
}

// ---- ticker dossier modal ----
async function openDossier(t) {
  if (!window.pywebview) return;
  const box = document.getElementById("dossier-box");
  document.getElementById("dossier-overlay").style.display = "block";
  box.innerHTML = `<span class="sub">loading ${esc(t)}…</span>`;
  let d;
  try { d = await pywebview.api.get_dossier(t); }
  catch (e) { box.innerHTML = `<span class="flag">failed to load: ${esc(e)}</span>`; return; }
  const fmtP = v => v == null ? "" : ` · P(beat SPY 3m) ${Math.round(v * 100)}%`;
  const apps = (d.appearances || []).map(a => `
    <div class="dj ${a.vet_verdict || ""}">
      <b>run ${a.run_id}</b> <span class="sub">${esc(a.date)}</span> ${chBadge(a.channel)} —
      ${a.vet_verdict ? `${VERDICT_BADGE[a.vet_verdict]} ${esc(a.vet_verdict)}
        <b>${a.vet_score ?? "?"}</b>${fmtP(a.vet_p_beat)}${
        a.vet_priced_in ? ` · priced-in ${piBadge(a.vet_priced_in)}` : ""}` : `<span class="sub">not judged</span>`}
      · <span class="sub">media ${a.composite ?? "?"}</span>
      <div class="thesis">${esc(a.theme || "")}</div>
      ${a.vet_note ? `<div class="thesis">${esc(a.vet_note)}</div>` : ""}
      <div class="sub">${a.flag_price ? `flagged @ $${a.flag_price}` : ""}
        ${["ret_2w","ret_1m","ret_3m"].some(k => a[k] != null)
          ? ` · returns: ${["ret_2w","ret_1m","ret_3m"].map(k =>
              a[k] != null ? `${k.slice(4)} ${a[k] > 0 ? "+" : ""}${a[k].toFixed(1)}%` : "").filter(Boolean).join(" / ")}` : ""}
        ${a.judged_by ? ` · ${esc(a.judged_by)}` : ""}</div>
    </div>`).join("") || '<span class="sub">never a media candidate</span>';
  box.innerHTML = `
    <div class="barrow">
      <h1 style="font-size:22px">${tickerLink(d.ticker)}${d.watchlisted ? " ⭐" : ""}</h1>
      <span class="sub">${esc(d.company || "")}</span>
      <span style="flex:1"></span>
      <button class="ghost" onclick="closeDossier()">✕ close</button>
    </div>
    <div class="sub" style="margin-top:4px">seen in ${d.times_seen} run(s)
      ${d.trajectory.length ? ` · judge trajectory: <b>${d.trajectory.join(" → ")}</b>` : ""}
      ${d.best_score != null ? ` · best ${d.best_score}` : ""}</div>
    ${d.holding ? `<h3>Your position</h3>
      <div class="thesis">qty ${d.holding.qty} · cost $${d.holding.cost_basis ?? "?"}
      ${d.holding.latest_eval ? ` — latest call: <b>${esc(d.holding.latest_eval.action || "")}</b>
        (${d.holding.latest_eval.score ?? "?"}) ${esc(d.holding.latest_eval.note || "")}
        <span class="sub">${esc(d.holding.latest_eval.evaluated_at || "")}</span>` : ""}</div>` : ""}
    <h3>Judgments (${(d.appearances || []).length})</h3>
    ${apps}
    ${(d.insider || []).length ? `<h3>Insider / congress activity</h3>` +
      d.insider.map(i => `<div class="thesis">${esc(i.fetched_at)} [${esc(i.source)}]
        ${esc(i.details || "")}${i.vet_verdict ? ` — judged ${VERDICT_BADGE[i.vet_verdict]}
        ${i.vet_score ?? ""}: ${esc(i.vet_note || "")}` : ""}</div>`).join("") : ""}
    ${(d.events || []).length ? `<h3>Channel firing history</h3><div class="thesis">${
      d.events.map(ev => `<span class="sub">${esc((ev.fired_at || "").slice(0, 10))}</span>
        ${chBadge(ev.channel)} ${ev.det_score ?? ""}`).join(" · ")}</div>` : ""}
    ${(d.signals || []).length ? `<h3>Signals</h3>` +
      d.signals.map(s => `<div class="thesis"><span class="sub">run ${s.run_id}</span>
        [${esc(s.source)}] ${esc(s.signal)}</div>`).join("") : ""}
    ${(d.mentions || []).length ? `<h3>Media mentions</h3><div class="sub">${
      d.mentions.map(m => `run ${m.run_id}: ${m.doc_count}`).join(" · ")}</div>` : ""}`;
}
function closeDossier() { document.getElementById("dossier-overlay").style.display = "none"; }
document.addEventListener("keydown", e => { if (e.key === "Escape") closeDossier(); });

function render(data) {
  DATA = data;
  const runsel = document.getElementById("runsel");
  const prev = runsel.value;
  const withCands = DATA.runs.filter(r => r.candidates > 0);
  runsel.innerHTML = withCands.map(r =>
    `<option value="${r.id}">run ${r.id} — ${r.date}</option>`).join("");
  if (withCands.length) {
    runsel.value = withCands.some(r => String(r.id) === prev)
      ? prev : withCands[withCands.length - 1].id;
  }
  renderCands();
  renderPending();
  renderWatchlist();
  renderLeaderboard();
  renderChannelPerf();
  renderRuns();
  const nPend = (DATA.pending || []).length;
  document.getElementById("judgebtn").textContent =
    nPend ? `Judge pending (${nPend})` : "Judge pending";
  document.getElementById("runinfo").textContent =
    `${nPend} pending · ${DATA.candidates.length} judged rows · ${DATA.runs.length} runs · ${DATA.generated}`;
}

function renderCands() {
  if (!DATA) return;
  const q = document.getElementById("q").value.toLowerCase();
  const run = Number(document.getElementById("runsel").value);
  let rows = DATA.candidates.filter(c => c.run_id === run);
  const vetnote = document.getElementById("vetnote");
  if (rows.length && rows.every(c => c.vet_score == null)) {
    const runrow = DATA.runs.find(r => r.id === run) || {};
    vetnote.textContent = `⚠️ no judge verdicts for this run — ${
      runrow.vet_note || "vet did not run"} · ranked by media score`;
    vetnote.style.display = "";
  } else vetnote.style.display = "none";
  const engEl = document.getElementById("engnote");
  const eng = (DATA.llm_stats || {})[run];
  if (eng) {
    engEl.textContent = `engine: ${eng.n} LLM calls · ${eng.ok} ok${
      eng.bad ? ` · ⚠️ ${eng.bad} failed` : ""} · ${(eng.secs / 60).toFixed(1)}m LLM time`;
    engEl.style.display = "";
  } else engEl.style.display = "none";
  if (q) rows = rows.filter(c =>
    (c.ticker + " " + c.company + " " + c.theme + " " + c.thesis).toLowerCase().includes(q));
  rows.sort((a,b) => { const x = sortVal(a,sortKey), y = sortVal(b,sortKey);
    return (x > y ? 1 : x < y ? -1 : 0) * sortDir; });
  if (!rows.length) {
    document.querySelector("#cands tbody").innerHTML =
      `<tr><td colspan="11" class="empty">${q ? "nothing matches the filter" :
        "nothing judged yet — sweep, then judge"}</td></tr>`;
    return;
  }
  document.querySelector("#cands tbody").innerHTML = rows.map(c => `
    <tr>
      <td>${tickerCell(c.ticker)}${(DATA.watchlist || []).some(w => w.ticker === c.ticker) ? " ⭐" : ""}${earnBadge(c.ticker)}
        ${c.theme_status === "escalating" ? ' <span class="flag">escalating</span>'
          : c.is_new ? ' <span class="new">new</span>' : ''}</td>
      <td>${chBadge(c.channel)}</td>
      <td>${esc(c.company)}<br><span class="thesis">${esc(c.meta)}</span></td>
      <td>${esc(c.theme)}</td>
      <td class="score">${c.vet_score != null ? c.vet_score : "—"}${
        c.prior_judgment && c.prior_judgment.score != null
          ? `<br><span class="sub" title="the judge's prior verdict on ${esc(c.prior_judgment.date)}">prev ${c.prior_judgment.score}</span>` : ""}</td>
      <td>${c.vet_verdict ? (VERDICT_BADGE[c.vet_verdict] + " " + c.vet_verdict) : "—"}</td>
      <td>${piBadge(c.vet_priced_in)}</td>
      <td>${c.composite ?? "?"}</td>
      <td>${c.novelty ?? ""}</td><td>${c.demand ?? ""}</td><td>${c.upside ?? ""}</td>
      <td><details><summary>thesis + evidence</summary>
        <div class="thesis">${esc(c.thesis)}</div>
        ${c.vet_verdict ? `<div class="${c.vet_verdict === "contradicted" ? "flag" : "thesis"}">
          ${c.vet_bull ? `<b>Bull:</b> ${esc(c.vet_bull)}<br>` : ""}
          ${c.vet_bear ? `<b>Bear:</b> ${esc(c.vet_bear)}<br>` : ""}
          <b>Judge ${
          {supported: "✅", mixed: "🟡", contradicted: "❌"}[c.vet_verdict]} ${esc(c.vet_verdict.toUpperCase())}:</b> ${esc(c.vet_note || "")}${
          (c.vet_numbers || []).length ? " — " + esc(c.vet_numbers.join(" · ")) : ""}
          ${c.vet_p_beat != null ? `<br><b>P(beats SPY, 3m):</b> ${Math.round(c.vet_p_beat * 100)}%` : ""}
          ${c.vet_priced_in ? `<br><b>Priced in:</b> ${piBadge(c.vet_priced_in)}` : ""}
          ${c.vet_model ? `<br><span class="sub">judged by ${esc(c.vet_model)} · prompt ${esc(c.vet_prompt_ver || "?")}</span>` : ""}</div>` : ""}
        ${(c.numbers || []).length ? `<div class="thesis"><b>Numbers:</b> ${esc(c.numbers.join(" · "))}</div>` : ""}
        ${c.flags.length ? `<div class="flag">⚠️ ${esc(c.flags.join(" · "))}</div>` : ""}
        ${(c.signals || []).length ? `<div class="thesis"><b>Signals:</b> ${esc(c.signals.join(" · "))}</div>` : ""}
        ${(c.battery_notes || []).length ? `<div class="thesis"><b>Checks:</b> ${esc(c.battery_notes.join(" · "))}</div>` : ""}
        ${(c.etf_peers || []).length ? `<div class="thesis"><b>ETF peers:</b> ${c.etf_peers.map(tickerLink).join(", ")}</div>` : ""}
        <div class="evidence">${c.evidence_urls.map(u =>
          `<a href="${esc(u)}" target="_blank" onclick="return openUrl('${esc(u)}')">${esc(u)}</a>`).join("")}</div>
      </details></td>
    </tr>`).join("");
}

// ---- all-time leaderboard ----
let lbKey = "latest", lbDir = -1;
function lbVal(d, k) {
  if (k === "latest") return d.latest_score ?? -1;
  if (k === "best") return d.best_score ?? -1;
  if (k === "seen") return d.times_seen;
  if (k === "verdict") return VERDICT_RANK[d.latest_verdict] ?? 0;
  if (k === "priced_in") return {low: 3, partial: 2, high: 1}[d.latest_priced_in] ?? 0;
  if (k === "p_beat") return d.latest_p_beat ?? -1;
  if (k === "judged") return d.last_judged || d.latest_date || "";  // newer sorts first (dir -1)
  if (k === "drift") return d.move_vs_spy ?? d.move_since_judged ?? -999;
  return d[k] ?? (k === "ticker" ? "" : -999);
}
function fmtRet(v) {
  if (v == null) return '<span class="sub">—</span>';
  const cls = v >= 0 ? "new" : "flag";
  return `<span class="${cls}">${v > 0 ? "+" : ""}${v.toFixed(1)}%</span>`;
}
function ageDays(d) {
  const j = d.last_judged || d.latest_date;
  return j ? Math.floor((Date.now() - Date.parse(j)) / 864e5) : null;
}
const DRIFT_THR = 8;  // % move since judged that marks a score as outrun
function renderLeaderboard() {
  const all = (DATA.leaderboard || []).slice();
  const hideOld = document.getElementById("lb-recent")?.checked;
  const flagDrift = document.getElementById("lb-drift")?.checked;
  let rows = hideOld ? all.filter(d => { const a = ageDays(d); return a != null && a <= 14; }) : all;
  rows.sort((a,b) => { const x = lbVal(a,lbKey), y = lbVal(b,lbKey);
    return (x > y ? 1 : x < y ? -1 : 0) * lbDir; });
  const pa = document.getElementById("prices-at");
  if (pa) pa.textContent = DATA.prices_at
    ? "prices as of " + new Date(DATA.prices_at).toLocaleString() : "prices not yet refreshed";
  const drifted = all.filter(d => d.move_since_judged != null
    && Math.abs(d.move_since_judged) >= DRIFT_THR).length;
  const cnt = document.getElementById("lb-count");
  if (cnt) cnt.textContent = ` — ${rows.length} names · ${drifted} drifted >${DRIFT_THR}% since judged`;
  document.querySelector("#lb tbody").innerHTML = rows.length ? rows.map(d => {
    const age = ageDays(d);
    const mv = d.move_since_judged;           // raw price move
    const ex = d.move_vs_spy;                 // benchmarked to SPY (the honest one)
    const outrun = mv != null && Math.abs(mv) >= DRIFT_THR;
    const chs = (d.channels || [d.latest_channel]).slice().reverse();
    const ageCell = age == null ? "—"
      : age === 0 ? "today" : age === 1 ? "1d ago" : `${age}d ago`;
    const primary = ex != null ? ex : mv;     // lead with vs-SPY when we have it
    const driftCell = primary == null ? '<span class="sub">—</span>'
      : `<span class="${primary >= 0 ? "new" : "flag"}" title="${ex != null ? "vs SPY over the same window" : "raw move (SPY benchmark unavailable)"}">${primary > 0 ? "+" : ""}${primary}%${ex != null ? "" : " raw"}</span>`
        + (ex != null && mv != null ? ` <span class="sub">(${mv > 0 ? "+" : ""}${mv}% raw)</span>` : "")
        + (outrun && flagDrift ? ' <span class="flag" title="price has moved far from where it was judged — the score predates this move; re-judge to refresh">⟳</span>' : "");
    return `<tr${outrun && flagDrift ? ' style="opacity:.6"' : ""}>
      <td>${tickerCell(d.ticker)}${(DATA.watchlist || []).some(w => w.ticker === d.ticker) ? " ⭐" : ""}${earnBadge(d.ticker)}</td>
      <td>${chs.map(chBadge).join(" ")}</td>
      <td class="score">${d.latest_score ?? "—"}</td>
      <td class="sub">${ageCell}</td>
      <td>${driftCell}</td>
      <td>${d.latest_verdict ? (VERDICT_BADGE[d.latest_verdict] + " " + d.latest_verdict) : "—"}</td>
      <td>${piBadge(d.latest_priced_in)}</td>
      <td>${d.latest_p_beat != null ? Math.round(d.latest_p_beat * 100) + "%" : "—"}</td>
      <td>${d.best_score ?? "—"}</td>
      <td>${d.times_seen}</td>
      <td class="sub">${(d.trajectory || []).join(" → ") || "—"}</td>
      <td>${fmtRet(d.ret_2w)}</td><td>${fmtRet(d.ret_1m)}</td><td>${fmtRet(d.ret_3m)}</td>
      <td class="thesis">${esc(d.latest_theme || "")}</td>
    </tr>`;
  }).join("")
    : `<tr><td colspan="15" class="empty">${all.length
        ? "nothing in this view — uncheck 'hide judged >14d ago'"
        : "nothing judged yet — run a sweep, then judge"}</td></tr>`;
}
async function refreshPrices() {
  if (!window.pywebview) { alert("Price refresh runs in the desktop app."); return; }
  const pa = document.getElementById("prices-at"); pa.textContent = "refreshing…";
  try { await pywebview.api.refresh_prices(); await refresh(); renderTab("leaderboard"); }
  catch (e) { pa.textContent = "refresh failed: " + e; }
}
document.querySelectorAll("#lb th[data-lk]").forEach(th =>
  th.addEventListener("click", () => {
    const k = th.dataset.lk;
    lbDir = (lbKey === k) ? -lbDir : (k === "ticker" ? 1 : -1);
    lbKey = k; renderLeaderboard();
  }));

function renderPending() {
  const rows = DATA.pending || [];
  document.querySelector("#pend tbody").innerHTML = rows.length ? rows.map(p => {
    const age = Math.max(0, Math.round((Date.now() - Date.parse(p.first_seen)) / 864e5));
    const arrow = p.trend == null ? "" : p.trend > 0.5 ? " ↑" : p.trend < -0.5 ? " ↓" : "";
    const fires = p.fires ? `×${p.fires}${arrow}` : "";
    return `<tr>
      <td>${tickerCell(p.ticker)}${earnBadge(p.ticker)}</td>
      <td>${chBadge(p.channel)}</td>
      <td class="thesis">${esc(p.why || "")}</td>
      <td class="score">${p.det_score ?? "—"}</td>
      <td class="sub" title="${p.trend != null ? `score ${p.trend > 0 ? "+" : ""}${p.trend} since first firing` : ""}">${fires}</td>
      <td class="sub">${age === 0 ? "today" : age + "d"}</td>
    </tr>`;
  }).join("")
    : '<tr><td colspan="6" class="empty">pool is empty — hit Sweep now</td></tr>';
}

function renderChannelPerf() {
  const el = document.getElementById("chperf");
  const rows = (DATA.channel_perf || []).filter(r => r.picks);
  if (!rows.length) { el.style.display = "none"; return; }
  el.style.display = "grid";
  el.style.gridTemplateColumns = "repeat(auto-fit, minmax(130px, 1fr))";
  el.style.gap = "10px";
  el.innerHTML = rows.map(r => {
    const mature = r.n_1m > 0;
    const avg = mature ? `${r.avg_1m > 0 ? "+" : ""}${r.avg_1m.toFixed(1)}%` : "—";
    const cls = !mature ? "" : r.avg_1m >= 0 ? "new" : "flag";
    const hit = mature ? `${Math.round(100 * r.wins_1m / r.n_1m)}% hit · n=${r.n_1m}` : "maturing";
    return `<div style="background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:8px 12px">
      <div>${chBadge(r.channel)} <span class="sub">1m avg</span></div>
      <div class="score ${cls}" style="font-size:18px">${avg}</div>
      <div class="sub">${hit}</div></div>`;
  }).join("");
}

function renderWatchlist() {
  const el = document.getElementById("watchlist"), wl = DATA.watchlist || [];
  el.style.display = wl.length ? "" : "none";
  el.innerHTML = wl.length ? "⭐ <b>Conviction watchlist</b> " +
    '<span class="sub">(judge-supported in 2+ recent runs)</span> — ' +
    wl.map(w => `${tickerLink(w.ticker)} <span class="sub">${w.times}× · best ${w.best ?? "?"}` +
                `</span>`).join(" · ") : "";
}

const STATUS_COLOR = {complete: "var(--green)", running: "var(--accent)",
                      aborted: "var(--amber)", failed: "var(--red)"};
function renderRuns() {
  document.querySelector("#runs tbody").innerHTML = DATA.runs.slice().reverse().map(r => `
    <tr><td>${r.id}</td><td>${r.date}</td>
    <td style="color:${STATUS_COLOR[r.status] || "var(--dim)"}">${r.status || ""}</td>
    <td>${r.items}</td>
    <td>${r.new_items}</td><td>${r.shortlist}</td><td>${r.candidates}</td></tr>`).join("");
}

document.getElementById("q").addEventListener("input", renderCands);
document.getElementById("runsel").addEventListener("change", renderCands);
document.querySelectorAll("#cands th[data-k]").forEach(th =>
  th.addEventListener("click", () => {
    const k = th.dataset.k;
    sortDir = (sortKey === k) ? -sortDir : (k === "ticker" || k === "company" ? 1 : -1);
    sortKey = k; renderCands();
  }));

// ---- app controls (only functional in the pywebview window) ----
const judgebtn = document.getElementById("judgebtn"), logEl = document.getElementById("log");
const sweepbtn = document.getElementById("sweepbtn");
const abortbtn = document.getElementById("abortbtn"), logwrap = document.getElementById("logwrap");
function appendLog(line) {              // called from Python during a scan
  logwrap.style.display = "block";
  if (!logEl.textContent) logwrap.open = true;  // auto-open on first line only
  logEl.textContent += line + "\\n";
  logEl.scrollTop = logEl.scrollHeight;
}

// ---- stage progress strip ----
const SCAN_STAGES = ["sources","signals","shortlist","content","extract","merge","numbers","vet","report"];
const SWEEP_STAGES = ["universe","media","pead","insider","revisions","screen","watch","pool"];
const JUDGE_STAGES = ["media","select","numbers","vet","report"];
const HOLD_STAGES = ["news","vet"];
const INS_STAGES = ["fetch","rank","vet"];
let stageT0 = null, stageTimer = null, stageList = null;
function setStage(s) {                  // called from Python: "extract 2/3", "vet", ...
  const base = s.split(" ")[0];
  // the active run kind pins its strip ("vet" appears in several lists)
  const list = (stageList && stageList.includes(base)) ? stageList
    : SWEEP_STAGES.includes(base) ? SWEEP_STAGES
    : JUDGE_STAGES.includes(base) ? JUDGE_STAGES
    : SCAN_STAGES.includes(base) ? SCAN_STAGES
    : INS_STAGES.includes(base) ? INS_STAGES : HOLD_STAGES;
  const idx = list.indexOf(base);
  const el = document.getElementById("stages");
  el.style.display = "flex";
  el.innerHTML = list.map((n, i) =>
    `<span class="stg ${i < idx ? "done" : i === idx ? "active" : ""}">` +
    `${i < idx ? "✓ " : ""}${n === base ? esc(s) : n}</span>`).join("")
    + '<span class="sub" id="elapsed"></span>';
  tickElapsed();
}
function startProgress(list) {
  stageList = list || null;
  stageT0 = Date.now();
  if (stageTimer) clearInterval(stageTimer);
  stageTimer = setInterval(tickElapsed, 1000);
  abortbtn.style.display = ""; abortbtn.disabled = false; abortbtn.textContent = "Abort";
}
function stopProgress() {
  if (stageTimer) clearInterval(stageTimer);
  stageTimer = null;
  abortbtn.style.display = "none";
}
function tickElapsed() {
  const e = document.getElementById("elapsed");
  if (!e || !stageT0) return;
  const s = Math.floor((Date.now() - stageT0) / 1000);
  e.textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}
async function abortRun() {
  abortbtn.disabled = true; abortbtn.textContent = "Aborting…";
  try { await pywebview.api.abort(); } catch (e) { appendLog("abort error: " + e); }
}

let watchdog = null;
function setRunning(b) {
  judgebtn.disabled = b; sweepbtn.disabled = b;
  if (b) { judgebtn.textContent = "Working…"; sweepbtn.textContent = "Working…"; }
  else { sweepbtn.textContent = "Sweep now"; }
  // a sub-second run can finish before its *Done callback is deliverable —
  // poll the backend so a lost signal can never strand the buttons
  if (b && !watchdog) {
    watchdog = setInterval(async () => {
      try {
        const r = await pywebview.api.is_running();
        if (!r.running) {
          appendLog("— run finished —");
          setRunning(false); stopProgress(); refresh();
        }
      } catch (e) { /* bridge not ready; keep polling */ }
    }, 3000);
  }
  if (!b && watchdog) { clearInterval(watchdog); watchdog = null; }
}
// a start call that came back {started:false} means another run owns the
// worker — reset the UI instead of waiting for a *Done that will never come
function startRejected(r) {
  if (r && r.started === false) {
    appendLog("not started: " + (r.reason || "another run is active"));
    setRunning(false); stopProgress();
    return true;
  }
  return false;
}
async function sweepNow() {
  if (!window.pywebview) { alert("Sweeps run in the desktop app (uv run scanner app)."); return; }
  setRunning(true); logEl.textContent = ""; logwrap.style.display = "block";
  startProgress(SWEEP_STAGES); setStage("universe");
  try { startRejected(await pywebview.api.run_sweep()); }
  catch (e) { appendLog("error: " + e); setRunning(false); stopProgress(); }
}
function sweepDone(ok) {
  setRunning(false); stopProgress();
  appendLog(ok ? "— sweep complete —" : "— sweep stopped (see log) —");
  refresh();
}
async function judgePending() {
  if (!window.pywebview) { alert("Judging runs in the desktop app (uv run scanner app)."); return; }
  setRunning(true); logEl.textContent = ""; logwrap.style.display = "block";
  startProgress(JUDGE_STAGES); setStage("media");
  try { startRejected(await pywebview.api.run_judgment()); }
  catch (e) { appendLog("error: " + e); setRunning(false); stopProgress(); }
}
async function judgeManual() {
  if (!window.pywebview) { alert("Judging runs in the desktop app (uv run scanner app)."); return; }
  const raw = document.getElementById("manual-tickers").value.trim();
  if (!raw) { alert("Enter one or more tickers first."); return; }
  setRunning(true); logEl.textContent = ""; logwrap.style.display = "block";
  startProgress(JUDGE_STAGES.filter(s => s !== "media")); setStage("select");
  try { startRejected(await pywebview.api.run_judgment(raw)); }
  catch (e) { appendLog("error: " + e); setRunning(false); stopProgress(); }
}
function judgeDone(ok) {
  setRunning(false); stopProgress();
  appendLog(ok ? "— judgment complete —" : "— judgment stopped (see log) —");
  refresh();
  // stay on Themes after a set-judge; otherwise show the fresh verdicts
  const active = document.querySelector(".tab.active")?.dataset.tab;
  renderTab(active === "themes" ? "themes" : "candidates");
}
function scanDone(ok) { judgeDone(ok); }  // legacy hook
async function refresh() {
  if (window.pywebview) render(await pywebview.api.get_data());
  else if (BAKED) render(BAKED);
}

// ---- tabs ----
function renderTab(name) {
  document.querySelectorAll(".tab").forEach(t =>
    t.classList.toggle("active", t.dataset.tab === name));
  for (const pane of ["themes", "pending", "candidates", "leaderboard", "insider", "holdings"])
    document.getElementById("tab-" + pane).style.display = name === pane ? "" : "none";
  if (name === "themes") loadThemes();
  if (name === "holdings") loadHoldings();
  if (name === "insider") loadInsider();
}
document.querySelectorAll(".tab").forEach(t =>
  t.addEventListener("click", () => renderTab(t.dataset.tab)));

// ---- themes (v7) — the landing surface ----
let THEMES = {themes: [], suggested: []};
async function loadThemes() {
  if (window.pywebview) { THEMES = await pywebview.api.get_themes(); }
  else { THEMES = {themes: (DATA || BAKED || {}).themes || [], suggested: [],
                   prices_at: (DATA || BAKED || {}).prices_at, readonly: true}; }
  renderThemes();
}
function drift(m) {
  const ex = m.move_vs_spy, raw = m.move_since_judged;
  const v = ex != null ? ex : raw;
  if (v == null) return '<span class="sub">—</span>';
  return `<span class="${v >= 0 ? "new" : "flag"}" title="${ex != null ? "vs SPY since judged" : "raw move"}">${v > 0 ? "+" : ""}${v}%</span>`
    + (ex != null && raw != null ? ` <span class="sub">(${raw > 0 ? "+" : ""}${raw}% raw)</span>` : "");
}
function memberRow(t, m) {
  const age = m.last_judged
    ? Math.floor((Date.now() - Date.parse(m.last_judged)) / 864e5) + "d" : "";
  const v = m.latest_verdict;
  return `<tr>
    <td>${tickerCell(m.ticker)}${earnBadge(m.ticker)}
      ${m.member_source === "scanner" ? '<span class="sub" title="added by the finder">🔎</span>' : ""}</td>
    <td class="score">${m.latest_score ?? "—"}</td>
    <td>${v ? VERDICT_BADGE[v] + " " + v : '<span class="sub">not judged</span>'}</td>
    <td>${piBadge(m.latest_priced_in)}</td>
    <td>${m.latest_p_beat != null ? Math.round(m.latest_p_beat * 100) + "%" : "—"}</td>
    <td>${drift(m)}</td>
    <td class="sub">${age}</td>
    <td><a href="#" class="sub" onclick="rmMember(${t.id},'${esc(m.ticker)}');return false">✕</a></td>
  </tr>`;
}
function renderThemes() {
  const pa = document.getElementById("themes-priced");
  pa.textContent = THEMES.prices_at ? "· prices " + new Date(THEMES.prices_at).toLocaleDateString() : "";
  document.getElementById("themes-list").innerHTML = (THEMES.themes || []).map(t => {
    const members = t.members.slice().sort((a, b) =>
      (b.latest_score ?? -1) - (a.latest_score ?? -1));
    const tip = t.top;
    return `<div style="border:1px solid var(--line);border-radius:10px;padding:12px 14px;margin-bottom:14px;background:var(--panel)">
      <div class="barrow">
        <h2 style="font-size:17px;margin:0">${esc(t.name)}</h2>
        <span class="sub">${t.n_members} names · ${t.n_judged} judged</span>
        ${tip ? `<span class="new" title="best fresh judged name in the set">▸ tip: <b>${esc(tip.ticker)}</b> ${tip.latest_score} ${esc(tip.latest_verdict || "")}</span>` : ""}
        <span style="flex:1"></span>
        <button class="ghost" onclick="findMembers(${t.id})" title="LLM scans for names in this theme">🔎 Find names</button>
        <button onclick="judgeTheme(${t.id})" title="judge every stock in this set (spends quota)">⚖ Judge set</button>
        <a href="#" class="sub" onclick="delTheme(${t.id},'${esc(t.name)}');return false">delete</a>
      </div>
      <p class="sub" style="margin:2px 0 8px">${esc(t.description || "")}</p>
      <table style="width:100%"><thead><tr>
        <th>Ticker</th><th>Judge</th><th>Verdict</th><th>Priced in</th><th>P(beat)</th>
        <th title="vs SPY since judged">Since judged</th><th>Age</th><th></th>
      </tr></thead><tbody>
        ${members.length ? members.map(m => memberRow(t, m)).join("")
          : '<tr><td colspan="8" class="empty">no names yet — add one or hit Find names</td></tr>'}
      </tbody></table>
      <div class="barrow" style="margin-top:6px">
        <input id="am-${t.id}" placeholder="add ticker" size="8">
        <button class="ghost" onclick="addMember(${t.id})">+ Add</button>
      </div>
    </div>`;
  }).join("") || '<p class="empty">no themes yet</p>';

  const sug = THEMES.suggested || [];
  document.getElementById("themes-suggested").innerHTML = sug.length
    ? `<h3 class="sub">Suggested themes (from recent scans — click to adopt)</h3>`
      + sug.map(s => `<div class="barrow" style="margin:4px 0">
          <button class="ghost" onclick="adoptTheme('${esc(s.name).replace(/'/g,"\\'")}')">+ ${esc(s.name.slice(0,60))}</button>
          <span class="sub">${s.n} names: ${s.tickers.slice(0,8).map(esc).join(", ")}</span>
        </div>`).join("")
    : "";
}
async function createTheme() {
  const name = document.getElementById("nt-name").value.trim();
  if (!name) { alert("name the theme first"); return; }
  await pywebview.api.create_theme(name, document.getElementById("nt-desc").value.trim(), "");
  document.getElementById("nt-name").value = ""; document.getElementById("nt-desc").value = "";
  loadThemes();
}
async function adoptTheme(name) { await pywebview.api.create_theme(name, "", ""); loadThemes(); }
async function delTheme(id, name) {
  if (!confirm("Delete theme '" + name + "'? (members are unlinked, not deleted)")) return;
  await pywebview.api.delete_theme(id); loadThemes();
}
async function addMember(id) {
  const el = document.getElementById("am-" + id); const tk = el.value.trim();
  if (!tk) return;
  await pywebview.api.add_theme_member(id, tk); el.value = ""; loadThemes();
}
async function rmMember(id, tk) { await pywebview.api.remove_theme_member(id, tk); loadThemes(); }
async function findMembers(id) {
  logwrap.style.display = "block"; appendLog("finding names…");
  try { const r = await pywebview.api.find_theme_members(id);
    appendLog("added: " + (r.added.join(", ") || "(none new)")); loadThemes(); }
  catch (e) { appendLog("finder error: " + e); }
}
async function judgeTheme(id) {
  setRunning(true); logEl.textContent = ""; logwrap.style.display = "block";
  startProgress(JUDGE_STAGES.filter(s => s !== "media")); setStage("select");
  try { startRejected(await pywebview.api.judge_theme(id)); }
  catch (e) { appendLog("error: " + e); setRunning(false); stopProgress(); }
}

// ---- insider channel (app only) ----
const insbtn = document.getElementById("insbtn");
async function loadInsider() {
  if (!window.pywebview) {
    document.querySelector("#ins tbody").innerHTML =
      '<tr><td colspan="8" class="empty">Insider scans live in the desktop app (uv run scanner app).</td></tr>';
    return;
  }
  renderInsider((await pywebview.api.get_insider()).rows || []);
}
function renderInsider(rows) {
  document.querySelector("#ins tbody").innerHTML = rows.length ? rows.map(r => `
    <tr>
      <td>${tickerCell(r.ticker)}</td>
      <td>${r.source === "insider" ? "🏢 insider" : "🏛️ congress"}</td>
      <td class="thesis">${esc(r.details || "")}</td>
      <td>${r.disclosure_lag_days != null
            ? `<span class="flag">~${Math.round(r.disclosure_lag_days)}d late</span>`
            : '<span class="new">≤2d</span>'}</td>
      <td>${r.det_score ?? ""}</td>
      <td class="score">${r.vet_score != null ? r.vet_score : "—"}</td>
      <td>${r.vet_verdict ? (VERDICT_BADGE[r.vet_verdict] + " " + r.vet_verdict) : "—"}</td>
      <td>${r.vet_verdict ? `<details><summary>bull / bear / judge</summary>
        ${r.vet_bull ? `<div class="thesis"><b>Bull:</b> ${esc(r.vet_bull)}</div>` : ""}
        ${r.vet_bear ? `<div class="thesis"><b>Bear:</b> ${esc(r.vet_bear)}</div>` : ""}
        <div class="thesis"><b>Judge:</b> ${esc(r.vet_note || "")}${
          (r.vet_numbers || []).length ? " — " + esc(r.vet_numbers.join(" · ")) : ""}${
          r.vet_p_beat != null ? `<br><b>P(beats SPY, 3m):</b> ${Math.round(r.vet_p_beat * 100)}%` : ""}</div>
        <div class="sub">buyers: ${esc((r.buyers || []).join(", "))}</div>
      </details>` : '<span class="sub">not judged (below vet_top)</span>'}</td>
    </tr>`).join("")
    : '<tr><td colspan="8" class="empty">no insider scan yet — hit Scan insider activity</td></tr>';
}
async function scanInsider() {
  if (!window.pywebview) { alert("Insider scans work in the desktop app."); return; }
  insbtn.disabled = true; insbtn.textContent = "Scanning…";
  logEl.textContent = ""; logwrap.style.display = "block";
  startProgress(INS_STAGES); setStage("fetch");
  try { await pywebview.api.scan_insider(); }
  catch (e) { appendLog("error: " + e); insbtn.disabled = false;
              insbtn.textContent = "Scan insider activity"; stopProgress(); }
}
function insiderDone(ok) {
  insbtn.disabled = false; insbtn.textContent = "Scan insider activity";
  stopProgress();
  appendLog(ok ? "— insider scan complete —" : "— insider scan stopped —");
  loadInsider();
}

// ---- holdings (app only) ----
const ACTION = {hold: ["= HOLD", "var(--dim)"], add: ["+ ADD", "var(--green)"],
                trim: ["− TRIM", "var(--amber)"]};
let HOLD = {holdings: [], evals: {}};

async function loadHoldings() {
  if (!window.pywebview) {
    document.querySelector("#holdings tbody").innerHTML =
      '<tr><td colspan="7" class="thesis">Holdings live in the desktop app (uv run scanner app).</td></tr>';
    return;
  }
  HOLD = await pywebview.api.get_holdings();
  renderHoldings();
}

function renderHoldings() {
  const rows = HOLD.holdings.filter(h => h.ticker !== "CASH");
  const cash = (HOLD.holdings.find(h => h.ticker === "CASH") || {}).qty || 0;
  const perf = HOLD.perf || {};
  const cost = rows.reduce((s, h) => s + (h.cost_basis || 0), 0);
  const value = rows.reduce((s, h) => s + (perf[h.ticker]?.value ?? h.cost_basis ?? 0), 0);
  const pl = value - cost;
  const plPct = cost ? (pl / cost) * 100 : 0;
  const asOf = HOLD.prices_at ? " · priced " + new Date(HOLD.prices_at).toLocaleDateString() : "";
  document.getElementById("bookinfo").innerHTML =
    `${rows.length} positions · cost $${Math.round(cost).toLocaleString()} · `
    + `value $${Math.round(value).toLocaleString()} `
    + `<span class="${pl >= 0 ? "new" : "flag"}">(${pl >= 0 ? "+" : ""}$${Math.round(pl).toLocaleString()}, ${plPct >= 0 ? "+" : ""}${plPct.toFixed(1)}%)</span>`
    + ` · cash $${Math.round(cash).toLocaleString()}${asOf}`;
  document.querySelector("#holdings tbody").innerHTML = rows.map(h => {
    const e = HOLD.evals[h.ticker];
    // position call (hold/add/trim on YOUR shares) — a different question from
    // the Judged tab's verdicts, which grade a discovery signal for new money
    const badge = e && ACTION[e.action]
      ? `<b style="color:${ACTION[e.action][1]}" title="position call from holdings-eval on ${
          esc((e.evaluated_at || "").slice(0, 10))} — hold/add/trim your shares; separate from the judge's signal verdicts on the Judged tab">${
          ACTION[e.action][0]}</b><div class="sub">${esc((e.evaluated_at || "").slice(0, 10))}</div>` : "—";
    const ed = (HOLD.earnings || {})[h.ticker];
    const edDays = ed ? Math.round((Date.parse(ed) - Date.now()) / 864e5) : null;
    const earn = ed && edDays >= 0
      ? ` <span class="${edDays <= 3 ? "flag" : "sub"}" title="scheduled earnings ${ed}">📅${
          edDays === 0 ? "today" : edDays + "d"}</span>` : "";
    const warns = (HOLD.watch || {})[h.ticker];
    const warnHtml = warns && warns.length
      ? `<div class="flag" style="font-size:12px">⚠ ${warns.map(esc).join(" · ")}</div>` : "";
    const p = perf[h.ticker];
    const plCell = !p ? '<span class="sub">—</span>'
      : `<span class="${p.pl_pct >= 0 ? "new" : "flag"}">${p.pl_pct > 0 ? "+" : ""}${p.pl_pct}%</span>`
        + `<div class="sub">${p.pl_dollars >= 0 ? "+" : ""}$${Math.round(p.pl_dollars).toLocaleString()}</div>`;
    const vsCell = !p || p.vs_spy == null ? '<span class="sub">—</span>'
      : `<span class="${p.vs_spy >= 0 ? "new" : "flag"}" title="P/L minus SPY since you added this position">${p.vs_spy > 0 ? "+" : ""}${p.vs_spy}%</span>`;
    return `<tr>
      <td>${tickerCell(h.ticker)}${earn}${warnHtml}</td>
      <td>${h.qty}</td><td>${h.cost_basis ?? ""}</td>
      <td>${p ? "$" + Math.round(p.value).toLocaleString() : "—"}</td>
      <td>${plCell}</td>
      <td>${vsCell}</td>
      <td>${badge}</td>
      <td class="score">${e && e.score != null ? e.score : ""}</td>
      <td>${e ? `<details><summary>bull / bear / call</summary>
        <div class="thesis"><b>Bull:</b> ${esc(e.bull)}</div>
        <div class="thesis"><b>Bear:</b> ${esc(e.bear)}</div>
        <div class="thesis"><b>Call:</b> ${esc(e.note)}${
          (e.numbers||[]).length ? " — " + esc(e.numbers.join(" · ")) : ""}</div>
        ${(e.catalysts||[]).length ? `<div class="thesis"><b>Recent catalysts:</b> ${
          e.catalysts.map(esc).join(" · ")}</div>` : ""}
        <div class="sub">evaluated ${esc((e.evaluated_at||"").slice(0,16).replace("T"," "))}</div>
      </details>` : '<span class="thesis">not evaluated</span>'}</td>
      <td><a href="#" onclick="delHolding('${esc(h.ticker)}');return false" class="sub">remove</a></td>
    </tr>`;
  }).join("");
}

async function addHolding() {
  const t = document.getElementById("ht").value.trim();
  const q = document.getElementById("hq").value.trim();
  const c = document.getElementById("hc").value.trim();
  if (!t || !q) return;
  await pywebview.api.save_holding(t, q, c);
  document.getElementById("ht").value = document.getElementById("hq").value =
    document.getElementById("hc").value = "";
  loadHoldings();
}
async function delHolding(t) { await pywebview.api.delete_holding(t); loadHoldings(); }
async function importHoldings() {
  const box = document.getElementById("hpaste");
  if (!box.value.trim()) return;
  await pywebview.api.import_holdings(box.value);
  box.value = ""; loadHoldings();
}

const evalbtn = document.getElementById("evalbtn");
async function evaluateHoldings() {
  if (!window.pywebview) { alert("Evaluate works in the desktop app."); return; }
  evalbtn.disabled = true; evalbtn.textContent = "Evaluating…";
  logEl.textContent = ""; logwrap.style.display = "block";
  startProgress(HOLD_STAGES); setStage("news");
  try { await pywebview.api.evaluate_holdings(); }
  catch (e) { appendLog("error: " + e); evalbtn.disabled = false;
              evalbtn.textContent = "Evaluate holdings"; stopProgress(); }
}
function holdingsDone(ok) {
  evalbtn.disabled = false; evalbtn.textContent = "Evaluate holdings";
  stopProgress();
  appendLog(ok ? "— evaluation complete —" : "— evaluation stopped —");
  loadHoldings();
}

function boot() {
  if (BAKED) { judgebtn.style.display = "none"; sweepbtn.style.display = "none";
               render(BAKED); renderTab("themes"); return; }  // static export
  const start = () => { refresh(); loadThemes(); };  // Themes is the landing tab
  if (window.pywebview && window.pywebview.api) start();
  else window.addEventListener("pywebviewready", start);
}
boot();
</script>
</body>
</html>
"""


def dashboard_html(baked_data: dict | None = None) -> str:
    """Full page. baked_data=None → app shell (fetches live); a dict → static export."""
    return TEMPLATE.replace("__DATA__", json.dumps(baked_data) if baked_data is not None else "null")


def build_data(conn) -> dict:
    from datetime import datetime, timezone

    runs = [
        {
            "id": r["id"],
            "date": (r["started_at"] or "")[:16].replace("T", " "),
            "status": r["status"],
            "kind": r["kind"] or "scan",
            "vet_note": r["vet_note"],
            "items": r["item_count"],
            "new_items": r["new_item_count"],
            "shortlist": r["shortlist_count"],
            "candidates": conn.execute(
                "SELECT COUNT(*) FROM candidates WHERE run_id=?", (r["id"],)
            ).fetchone()[0],
        }
        for r in conn.execute("SELECT * FROM runs ORDER BY id")
    ]

    candidates = []
    seen_before: set[str] = set()
    for r in conn.execute(
        """SELECT c.*, t.name AS theme, t.thesis, t.novelty, t.demand, t.upside,
                  t.status AS theme_status, t.etf_peers
           FROM candidates c JOIN themes t ON t.id = c.theme_id ORDER BY c.run_id"""
    ):
        d = dict(r)
        e = json.loads(d.pop("enrichment") or "{}")
        meta_parts = [p for p in (
            d.get("role") or None,
            e.get("sector"),
            f"mkt cap ${e['market_cap'] / 1e9:.1f}B" if e.get("market_cap") else None,
            f"3M {e['chg_3m_pct']:+.0f}%" if e.get("chg_3m_pct") is not None else None,
        ) if p]
        candidates.append({
            **{k: d[k] for k in ("run_id", "ticker", "company", "theme", "thesis",
                                 "novelty", "demand", "upside", "composite", "theme_status")},
            "evidence_urls": json.loads(d["evidence_urls"]),
            "flags": json.loads(d["flags"]),
            "meta": " · ".join(meta_parts),
            "numbers": e.get("scorecard_facts", []),
            "battery_notes": e.get("battery_notes", []),
            "signals": e.get("signals", []),
            "prior_judgment": e.get("prior_judgment"),
            "channel": d.get("channel") or "media",
            "vet_verdict": d.get("vet_verdict"),
            "vet_score": d.get("vet_score"),
            "vet_note": d.get("vet_note"),
            "vet_bull": d.get("vet_bull"),
            "vet_bear": d.get("vet_bear"),
            "vet_numbers": json.loads(d.get("vet_numbers") or "[]"),
            "vet_p_beat": d.get("vet_p_beat"),
            "vet_priced_in": d.get("vet_priced_in"),
            "vet_model": d.get("vet_model"),
            "vet_prompt_ver": d.get("vet_prompt_ver"),
            "etf_peers": json.loads(d.get("etf_peers") or "[]"),
            "is_new": d["ticker"] not in seen_before,
        })
        seen_before.add(d["ticker"])

    from . import db as _db
    lb = _db.leaderboard(conn)
    # firing history per (ticker, channel): how many sweeps it has fired and
    # how the det score moved since the first firing (persistence is signal)
    ev_stats = {(r["ticker"], r["channel"]): r for r in conn.execute(
        """SELECT ticker, channel, COUNT(*) AS fires,
                  (SELECT det_score FROM channel_events e2 WHERE e2.ticker=e.ticker
                     AND e2.channel=e.channel ORDER BY id LIMIT 1) AS first_score,
                  (SELECT det_score FROM channel_events e2 WHERE e2.ticker=e.ticker
                     AND e2.channel=e.channel ORDER BY id DESC LIMIT 1) AS last_score
           FROM channel_events e GROUP BY ticker, channel""")}
    pending = []
    for p in _db.get_pending(conn):
        row = {k: p[k] for k in ("ticker", "channel", "det_score", "why",
                                 "first_seen", "last_seen")}
        s = ev_stats.get((p["ticker"], p["channel"]))
        row["fires"] = s["fires"] if s else None
        row["trend"] = (round(s["last_score"] - s["first_score"], 2)
                        if s and s["first_score"] is not None
                        and s["last_score"] is not None else None)
        pending.append(row)
    # per-run LLM engine stats from the llm_calls ledger
    llm_stats = {r["run_id"]: {"n": r["n"], "ok": r["ok"], "bad": r["bad"],
                               "secs": r["secs"] or 0}
                 for r in conn.execute(
                     """SELECT run_id, COUNT(*) AS n, SUM(status='ok') AS ok,
                               SUM(status IN ('error','quota')) AS bad,
                               SUM(duration_s) AS secs
                        FROM llm_calls WHERE run_id IS NOT NULL
                        GROUP BY run_id""")}
    channel_perf = _db.channel_performance(conn)
    try:
        from .config import load_config
        window = load_config().get("watchlist", {}).get("window_days", 14)
    except Exception:
        window = 14
    watchlist = [
        {"ticker": w["ticker"], "times": w["times"], "best": w["best_score"],
         "theme": w["latest_theme"], "last_seen": (w["last_seen"] or "")[:10]}
        for w in _db.conviction_watchlist(conn, window)
    ]

    return {
        "runs": runs,
        "candidates": candidates,
        "leaderboard": lb,
        "pending": pending,
        "channel_perf": channel_perf,
        "llm_stats": llm_stats,
        "themes": _db.themes_with_members(conn),
        "earnings": _db.earnings_dates(conn),
        "prices_at": next(iter(_db.price_snapshot(conn).values()), {}).get("checked_at"),
        "watchlist": watchlist,
        "generated": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
    }


def write_dashboard(conn) -> str:
    REPORTS_DIR.mkdir(exist_ok=True)
    path = REPORTS_DIR / "dashboard.html"
    path.write_text(dashboard_html(build_data(conn)))
    return str(path)
