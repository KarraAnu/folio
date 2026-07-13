import json

import pytest

from scanner.analyze import ClaudeQuotaError, _flatten_ideas, parse_claude_output


def envelope(result: str, is_error: bool = False) -> str:
    return json.dumps({"type": "result", "is_error": is_error, "result": result})


def test_clean_json():
    out = parse_claude_output(envelope('{"ideas": [1, 2]}'))
    assert out == {"ideas": [1, 2]}


def test_markdown_fenced_json():
    out = parse_claude_output(envelope('```json\n{"ok": true}\n```'))
    assert out == {"ok": True}


def test_bare_fence():
    out = parse_claude_output(envelope('```\n{"ok": true}\n```'))
    assert out == {"ok": True}


def test_prose_around_json():
    out = parse_claude_output(envelope('Here you go:\n{"ok": true}\nHope that helps!'))
    assert out == {"ok": True}


def test_error_envelope_raises():
    with pytest.raises(RuntimeError, match="Not logged in"):
        parse_claude_output(envelope("Not logged in · Please run /login", is_error=True))


def test_session_limit_raises_quota_error():
    # ClaudeQuotaError subclasses RuntimeError, so generic handlers still catch it
    with pytest.raises(ClaudeQuotaError, match="resets 5:40am"):
        parse_claude_output(envelope(
            "You've hit your session limit · resets 5:40am (America/Los_Angeles)",
            is_error=True))


def test_no_json_raises():
    with pytest.raises(ValueError, match="no JSON object"):
        parse_claude_output(envelope("I could not find any ideas."))


def test_malformed_json_raises():
    with pytest.raises(json.JSONDecodeError):
        parse_claude_output(envelope('{"ideas": [not, valid,]}'))


def test_truncated_json_raises_value_error():
    # no closing brace at all -> "no JSON object" path
    with pytest.raises(ValueError):
        parse_claude_output(envelope('{"ideas": [truncated'))


def test_flatten_ideas_fallback():
    ideas = [
        {"theme": "T1", "thesis": "th1", "novelty": 8, "demand": 6, "upside": 7,
         "evidence_urls": ["u1"],
         "tickers": [{"ticker": "aapl", "company": "Apple", "role": "direct"},
                     {"ticker": "MSFT", "company": "Microsoft", "role": "shovel"}]},
        {"theme": "T1", "thesis": "dup", "tickers": [{"ticker": "AAPL"}]},  # dup (ticker, theme)
        {"theme": "T2", "thesis": "th2", "tickers": [{}]},  # no ticker -> dropped
    ]
    out = _flatten_ideas(ideas)
    assert [(c["ticker"], c["theme"]) for c in out] == [("AAPL", "T1"), ("MSFT", "T1")]
    assert out[0]["theme_status"] == "new"
    assert out[0]["evidence_urls"] == ["u1"]


# ---- parallel chunked extraction ----

def _items(n):
    from scanner.db import Item
    return [Item("src", str(i), f"title {i}", "", f"http://u/{i}", 1.0, None)
            for i in range(n)]


def _cfg(**kw):
    return {"analyze": {"chunk_size": 40, "max_candidates": 5, **kw}}


def test_analyze_parallel_chunks_merge(monkeypatch):
    from scanner import analyze as mod

    def fake_call(prompt, model="", cancel=None, progress=print, label=""):
        if "MEDIA ITEMS:" in prompt:  # extraction chunk
            return {"ideas": [{"theme": "T", "thesis": "th", "novelty": 5,
                               "demand": 5, "upside": 5, "evidence_items": [0],
                               "tickers": [{"ticker": "AAA", "company": "A"}]}]}
        # merge sees short evidence ids, not URLs
        assert '"e0"' in prompt and "http://u/" not in prompt
        return {"candidates": [{"ticker": "AAA", "company": "A", "theme": "T",
                                "thesis": "th", "theme_status": "new",
                                "etf_keyword": "", "novelty": 5, "demand": 5,
                                "upside": 5, "composite": 5.0,
                                "evidence_urls": ["e0"]}]}

    monkeypatch.setattr(mod, "_call_with_retry", fake_call)
    out = mod.analyze(_items(80), _cfg(parallel_chunks=2), progress=lambda *_: None)
    assert len(out) == 1 and out[0]["ticker"] == "AAA"
    # ids mapped back to real URLs (chunk completion order varies: e0 is
    # whichever chunk's idea landed first)
    assert out[0]["evidence_urls"][0] in ("http://u/0", "http://u/40")


def test_analyze_quota_returns_empty(monkeypatch):
    from scanner import analyze as mod

    def fake_call(prompt, model="", cancel=None, progress=print, label=""):
        raise mod.ClaudeQuotaError("session limit · resets 5:40am")

    lines = []
    monkeypatch.setattr(mod, "_call_with_retry", fake_call)
    out = mod.analyze(_items(80), _cfg(), progress=lines.append)
    assert out == []
    assert any("limit exhausted" in ln for ln in lines)


def test_analyze_abort_propagates(monkeypatch):
    from scanner import analyze as mod
    from scanner.cancel import ScanAborted

    def fake_call(prompt, model="", cancel=None, progress=print, label=""):
        raise ScanAborted

    monkeypatch.setattr(mod, "_call_with_retry", fake_call)
    with pytest.raises(ScanAborted):
        mod.analyze(_items(80), _cfg(), progress=lambda *_: None)
