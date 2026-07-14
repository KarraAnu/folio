"""Email digest: scan results / holdings calls to the user's Gmail, so results
reach the phone without the Mac. Plain smtplib + a Gmail App Password from .env
(GMAIL_ADDRESS, GMAIL_APP_PASSWORD, optional DIGEST_TO). Missing creds → quiet
skip, same degradation pattern as the FMP key.
"""
import html
import os
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from . import db

_BADGE = {"supported": "✅", "mixed": "🟡", "contradicted": "❌"}
_PI = {"low": "🟢", "partial": "🟡", "high": "🔴"}
_ACTION = {"hold": ("HOLD", "#6b7280"), "add": ("ADD", "#16a34a"),
           "trim": ("TRIM", "#d97706")}

_TH = ("text-align:left;padding:6px 10px;border-bottom:2px solid #ddd;"
       "font-size:13px;color:#555")
_TD = "padding:6px 10px;border-bottom:1px solid #eee;font-size:14px"


def _creds() -> tuple[str, str, str] | None:
    addr = os.environ.get("GMAIL_ADDRESS", "").strip()
    # Google shows app passwords as "xxxx xxxx xxxx xxxx"; the spaces are only
    # for readability — strip all whitespace so a pasted-with-spaces value works
    pw = "".join(os.environ.get("GMAIL_APP_PASSWORD", "").split())
    if not addr or not pw:
        return None
    return addr, pw, os.environ.get("DIGEST_TO", "").strip() or addr


def email_enabled(cfg: dict) -> bool:
    return bool(cfg.get("email", {}).get("enabled", True) and _creds())


def _e(s) -> str:
    return html.escape(str(s if s is not None else ""))


def render_scan_digest(conn, run_id: int, cfg: dict) -> tuple[str, str]:
    """(subject, html_body) for one run's results."""
    run = conn.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
    cands = db.candidates_for_run(conn, run_id)
    cands.sort(key=lambda c: c["vet_score"] if c.get("vet_score") is not None
               else c.get("composite") or 0, reverse=True)
    date = (run["started_at"] or "")[:10]
    subject = f"Media scan #{run_id} — {len(cands)} candidates ({date})"

    rows = "".join(
        f"<tr><td style='{_TD}'>{i}</td>"
        f"<td style='{_TD}'><b>{_e(c['ticker'])}</b> "
        f"<span style='color:#999;font-size:11px'>{_e(c.get('channel') or 'media')}</span></td>"
        f"<td style='{_TD}'>{c['vet_score'] if c.get('vet_score') is not None else '—'}</td>"
        f"<td style='{_TD}'>{_BADGE.get(c.get('vet_verdict'), '—')} {_e(c.get('vet_verdict') or '')}"
        + (f" <span style='color:#999;font-size:11px'>· {_PI.get(c['vet_priced_in'], '')} "
           f"{_e(c['vet_priced_in'])} priced-in</span>" if c.get("vet_priced_in") else "")
        + f"</td><td style='{_TD};color:#555'>{_e((c.get('theme') or '')[:70])}</td></tr>"
        for i, c in enumerate(cands, 1))

    vetless = ""
    if cands and all(c.get("vet_score") is None for c in cands):
        reason = (run["vet_note"] if "vet_note" in run.keys() and run["vet_note"]
                  else "vet did not run")
        vetless = (f"<p style='color:#b45309;font-size:13px'>⚠️ No judge verdicts — "
                   f"{_e(reason)}. Ranked by media score.</p>")

    watch = db.conviction_watchlist(conn, cfg.get("watchlist", {}).get("window_days", 14))
    watch_html = ""
    if watch:
        picks = " · ".join(f"<b>{_e(w['ticker'])}</b> ({w['times']}× supported, "
                           f"best {w['best_score'] or '?'})" for w in watch)
        watch_html = (f"<p style='font-size:14px'>⭐ <b>Conviction watchlist</b> "
                      f"(supported in 2+ recent runs): {picks}</p>")

    notes = "".join(
        f"<p style='font-size:13px;margin:4px 0'><b>{_e(c['ticker'])}</b> "
        f"{_BADGE.get(c.get('vet_verdict'), '')} — {_e(c.get('vet_note') or '')}</p>"
        for c in cands[:3] if c.get("vet_note"))

    # holdings early-warning (computed by the latest sweep) + upcoming reports
    hw = db.holdings_watch(conn)
    edates = db.earnings_dates(conn)
    holds = {h["ticker"] for h in db.get_holdings(conn) if h["ticker"] != "CASH"}
    reporting = sorted((t, d) for t, d in edates.items() if t in holds)
    hw_html = ""
    if hw or reporting:
        items = "".join(
            f"<p style='font-size:13px;margin:3px 0'>⚠️ <b>{_e(r['ticker'])}</b> — "
            f"{_e(' · '.join(r['flags']))}</p>" for r in hw)
        if reporting:
            items += ("<p style='font-size:13px;margin:3px 0'>📅 Earnings: "
                      + " · ".join(f"<b>{_e(t)}</b> {_e(d)}" for t, d in reporting)
                      + "</p>")
        hw_html = f"<h3 style='margin-bottom:2px'>Holdings watch</h3>{items}"

    body = f"""<div style="font-family:-apple-system,'Segoe UI',sans-serif;max-width:640px">
<h2 style="margin-bottom:4px">Media scan #{run_id} — {date}</h2>
<p style="color:#555;font-size:13px">{run['item_count']} items ({run['new_item_count']} new),
{run['shortlist_count']} shortlisted, {len(cands)} candidates.
Ranked by judge score. Not investment advice.</p>
{vetless}{watch_html}
<table style="border-collapse:collapse;width:100%">
<tr><th style="{_TH}">#</th><th style="{_TH}">Ticker</th><th style="{_TH}">Judge</th>
<th style="{_TH}">Verdict</th><th style="{_TH}">Theme</th></tr>
{rows}
</table>
<h3 style="margin-bottom:2px">Top judge calls</h3>
{notes}
{hw_html}
<p style="color:#999;font-size:12px">Full report with bull/bear/evidence: reports/{date}-run{run_id}.md (desktop app)</p>
</div>"""
    return subject, body


def render_holdings_digest(conn, cfg: dict) -> tuple[str, str]:
    """(subject, html_body) for the latest holdings evaluations."""
    evals = db.latest_holding_evals(conn)
    order = {"add": 0, "trim": 1, "hold": 2}
    items = sorted(evals.values(), key=lambda e: (order.get(e.get("action"), 3),
                                                  -(e.get("score") or 0)))
    n_add = sum(1 for e in items if e.get("action") == "add")
    n_trim = sum(1 for e in items if e.get("action") == "trim")
    subject = f"Holdings check — {n_add} add / {n_trim} trim / {len(items) - n_add - n_trim} hold"

    rows = ""
    for e in items:
        label, color = _ACTION.get(e.get("action"), ("?", "#999"))
        rows += (f"<tr><td style='{_TD}'><b>{_e(e['ticker'])}</b></td>"
                 f"<td style='{_TD};color:{color}'><b>{label}</b></td>"
                 f"<td style='{_TD}'>{e.get('score') if e.get('score') is not None else '—'}</td>"
                 f"<td style='{_TD};color:#555'>{_e((e.get('note') or '')[:90])}</td></tr>")

    body = f"""<div style="font-family:-apple-system,'Segoe UI',sans-serif;max-width:640px">
<h2 style="margin-bottom:4px">Holdings evaluation</h2>
<p style="color:#555;font-size:13px">Bull/bear/judge on each position with fresh
headlines. Advisory only — not investment advice.</p>
<table style="border-collapse:collapse;width:100%">
<tr><th style="{_TH}">Ticker</th><th style="{_TH}">Call</th><th style="{_TH}">Score</th>
<th style="{_TH}">Why</th></tr>
{rows}
</table>
</div>"""
    return subject, body


def render_insider_digest(conn, cfg: dict) -> tuple[str, str]:
    """(subject, html_body) for the latest insider scan."""
    rows = db.latest_insider_batch(conn)
    judged = [r for r in rows if r.get("vet_verdict")]
    subject = (f"Insider scan — {len(judged)} judged of {len(rows)} "
               f"({sum(1 for r in rows if r['source'] == 'insider')} insider / "
               f"{sum(1 for r in rows if r['source'] == 'congress')} congress)")
    body_rows = ""
    for r in rows[:15]:
        lag = (f"{r['disclosure_lag_days']:.0f}d late"
               if r.get("disclosure_lag_days") is not None else "≤2d")
        body_rows += (
            f"<tr><td style='{_TD}'><b>{_e(r['ticker'])}</b></td>"
            f"<td style='{_TD}'>{_e(r['source'])} <span style='color:#999'>({lag})</span></td>"
            f"<td style='{_TD}'>{r['vet_score'] if r.get('vet_score') is not None else '—'}"
            f" {_BADGE.get(r.get('vet_verdict'), '')}</td>"
            f"<td style='{_TD};color:#555'>{_e((r.get('vet_note') or r.get('details') or '')[:90])}</td></tr>")
    body = f"""<div style="font-family:-apple-system,'Segoe UI',sans-serif;max-width:640px">
<h2 style="margin-bottom:4px">Insider activity scan</h2>
<p style="color:#555;font-size:13px">Stocks surfaced ONLY by insider (Form 4, ≤2-day lag)
or congress (30-45 day disclosure lag) buying; top names judged against fresh numbers.
Not investment advice.</p>
<table style="border-collapse:collapse;width:100%">
<tr><th style="{_TH}">Ticker</th><th style="{_TH}">Source</th><th style="{_TH}">Judge</th>
<th style="{_TH}">Call / activity</th></tr>
{body_rows}
</table>
</div>"""
    return subject, body


def maybe_email_insider(conn, cfg: dict, progress=print) -> bool:
    if not email_enabled(cfg):
        return False
    return send_email(*render_insider_digest(conn, cfg), progress=progress)


def send_email(subject: str, html_body: str, progress=print) -> bool:
    creds = _creds()
    if not creds:
        return False
    addr, pw, to = creds
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = addr
    msg["To"] = to
    msg.attach(MIMEText(html_body, "html"))
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as smtp:
            smtp.login(addr, pw)
            smtp.sendmail(addr, [to], msg.as_string())
        progress(f"  digest emailed to {to}")
        return True
    except Exception as e:
        progress(f"  digest email failed ({e}) — results are still in the app/report")
        return False


def maybe_email_scan(conn, run_id: int, cfg: dict, progress=print) -> bool:
    if not email_enabled(cfg):
        return False
    return send_email(*render_scan_digest(conn, run_id, cfg), progress=progress)


def maybe_email_holdings(conn, cfg: dict, progress=print) -> bool:
    if not email_enabled(cfg):
        return False
    return send_email(*render_holdings_digest(conn, cfg), progress=progress)
