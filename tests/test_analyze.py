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
