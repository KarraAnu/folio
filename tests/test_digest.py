from unittest.mock import MagicMock, patch

import scanner.db as sdb
from scanner.digest import (email_enabled, render_holdings_digest,
                            render_scan_digest, send_email)


def _seeded_conn(tmp_path, monkeypatch):
    monkeypatch.setattr(sdb, "DB_PATH", tmp_path / "t.db")
    conn = sdb.connect()
    run_id = sdb.start_run(conn)
    sdb.save_results(conn, run_id, [
        {"ticker": "FIX", "company": "Comfort Systems", "theme": "liquid cooling",
         "thesis": "retrofit capex", "composite": 6.7, "vet_verdict": "supported",
         "vet_score": 7.5, "vet_note": "elite ROIC at a peer discount"},
        {"ticker": "CBAT", "company": "CBAK", "theme": "power",
         "thesis": "battery", "composite": 6.7, "vet_verdict": "contradicted",
         "vet_score": 2.0, "vet_note": "distressed microcap"},
    ])
    sdb.finish_run(conn, run_id, 100, 10, 50)
    return conn, run_id


def test_scan_digest_renders_ranked(tmp_path, monkeypatch):
    conn, run_id = _seeded_conn(tmp_path, monkeypatch)
    subject, body = render_scan_digest(conn, run_id, {})
    assert f"#{run_id}" in subject and "2 candidates" in subject
    assert body.index("FIX") < body.index("CBAT")  # judge-ranked
    assert "7.5" in body and "✅" in body
    assert "elite ROIC" in body                    # top judge call


def test_scan_digest_includes_watchlist(tmp_path, monkeypatch):
    conn, run1 = _seeded_conn(tmp_path, monkeypatch)
    run2 = sdb.start_run(conn)                     # FIX supported twice, recent
    sdb.save_results(conn, run2, [
        {"ticker": "FIX", "company": "Comfort Systems", "theme": "liquid cooling",
         "thesis": "retrofit capex", "composite": 6.7, "vet_verdict": "supported",
         "vet_score": 8.0}])
    sdb.finish_run(conn, run2, 1, 1, 1)
    _, body = render_scan_digest(conn, run2, {})
    assert "Conviction watchlist" in body and "FIX" in body
    wl = sdb.conviction_watchlist(conn, 14)
    assert [w["ticker"] for w in wl] == ["FIX"] and wl[0]["times"] == 2


def test_holdings_digest_orders_actions(tmp_path, monkeypatch):
    monkeypatch.setattr(sdb, "DB_PATH", tmp_path / "t.db")
    conn = sdb.connect()
    for t, a, s in (("MSFT", "add", 8.0), ("CEG", "hold", 6.0), ("IONQ", "trim", 3.0)):
        sdb.save_holding_eval(conn, {"ticker": t, "action": a, "score": s,
                                     "note": f"{t} note"})
    subject, body = render_holdings_digest(conn, {})
    assert "1 add / 1 trim / 1 hold" in subject
    assert body.index("MSFT") < body.index("IONQ") < body.index("CEG")


def test_email_enabled_needs_creds(monkeypatch):
    monkeypatch.delenv("GMAIL_ADDRESS", raising=False)
    monkeypatch.delenv("GMAIL_APP_PASSWORD", raising=False)
    assert not email_enabled({"email": {"enabled": True}})
    monkeypatch.setenv("GMAIL_ADDRESS", "a@gmail.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "xxxx")
    assert email_enabled({})
    assert not email_enabled({"email": {"enabled": False}})


def test_send_email_smtp_flow(monkeypatch):
    monkeypatch.setenv("GMAIL_ADDRESS", "a@gmail.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "xxxx")
    monkeypatch.setenv("DIGEST_TO", "phone@gmail.com")
    smtp = MagicMock()
    with patch("smtplib.SMTP_SSL") as ctor:
        ctor.return_value.__enter__.return_value = smtp
        assert send_email("subj", "<p>hi</p>", progress=lambda *_: None)
    smtp.login.assert_called_once_with("a@gmail.com", "xxxx")
    (frm, to, payload) = smtp.sendmail.call_args[0]
    assert frm == "a@gmail.com" and to == ["phone@gmail.com"]
    assert "subj" in payload


def test_app_password_spaces_stripped(monkeypatch):
    # Google displays app passwords as "xxxx xxxx xxxx xxxx" — SMTP login needs
    # them contiguous, so a value pasted with spaces must be normalized
    monkeypatch.setenv("GMAIL_ADDRESS", "a@gmail.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "abcd efgh ijkl mnop")
    smtp = MagicMock()
    with patch("smtplib.SMTP_SSL") as ctor:
        ctor.return_value.__enter__.return_value = smtp
        send_email("subj", "<p>hi</p>", progress=lambda *_: None)
    smtp.login.assert_called_once_with("a@gmail.com", "abcdefghijklmnop")
