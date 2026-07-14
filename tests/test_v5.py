"""v5: judgment provenance + probabilities, batched vet, quota budget guard."""
from unittest.mock import patch

import scanner.budget as budget
import scanner.vet as vet
from scanner.vet import VET_PROMPT, VET_TOOLS, prompt_version, vet_candidates


def _ok_result(tickers, p=0.6, priced_in="partial"):
    return ({"vettings": [{"ticker": t, "verdict": "supported", "score": 7.0,
                           "bull": "b", "bear": "r", "note": "n",
                           "p_beat_spy_3m": p, "priced_in": priced_in,
                           "key_numbers": []}
                          for t in tickers]}, "ok")


def _cands(tickers):
    return [{"ticker": t, "theme": "t", "thesis": "th"} for t in tickers]


def _cfg(tmp_path, **vet_extra):
    (tmp_path / "server.py").touch()
    return {"vet": {"enabled": True, **vet_extra},
            "stock_assist": {"path": str(tmp_path)}}


# ---- provenance + probability ----

def test_judgments_are_stamped(tmp_path, monkeypatch):
    monkeypatch.setattr(vet, "_run_vet",
                        lambda p, b, *a, **k: _ok_result([x["ticker"] for x in b]))
    cands = _cands(["AAA"])
    note = vet_candidates(cands, _cfg(tmp_path, model="opus"),
                          progress=lambda *_: None)
    c = cands[0]
    assert c["vet_model"] == "opus"
    assert c["vet_prompt_ver"] == prompt_version(VET_PROMPT)
    assert len(c["vet_prompt_ver"]) == 8
    assert c["vet_p_beat"] == 0.6
    assert note.startswith("ok: verdicts for 1/1")


def test_bad_probability_dropped(tmp_path, monkeypatch):
    monkeypatch.setattr(vet, "_run_vet",
                        lambda p, b, *a, **k: _ok_result(["AAA"], p=1.7))
    cands = _cands(["AAA"])
    vet_candidates(cands, _cfg(tmp_path), progress=lambda *_: None)
    assert "vet_p_beat" not in cands[0]      # out-of-range -> not stored
    assert cands[0]["vet_score"] == 7.0      # rest of the verdict still lands


def test_priced_in_persisted_and_validated(tmp_path, monkeypatch):
    monkeypatch.setattr(vet, "_run_vet",
                        lambda p, b, *a, **k: _ok_result([x["ticker"] for x in b]))
    cands = _cands(["AAA"])
    vet_candidates(cands, _cfg(tmp_path), progress=lambda *_: None)
    assert cands[0]["vet_priced_in"] == "partial"
    # the judge is asked to commit to the dimension in the prompt
    assert '"priced_in"' in VET_PROMPT and '"high"' in VET_PROMPT
    # an off-schema value is dropped, not stored
    monkeypatch.setattr(vet, "_run_vet",
                        lambda p, b, *a, **k: _ok_result(["BBB"], priced_in="very"))
    cands = _cands(["BBB"])
    vet_candidates(cands, _cfg(tmp_path), progress=lambda *_: None)
    assert "vet_priced_in" not in cands[0]


def test_prompt_version_changes_with_prompt():
    assert prompt_version("a") != prompt_version("b")
    assert prompt_version("a") == prompt_version("a")


# ---- batched vet ----

def test_vet_splits_into_batches(tmp_path, monkeypatch):
    calls = []

    def fake_run_vet(prompt, brief, *a, **k):
        calls.append([b["ticker"] for b in brief])
        return _ok_result([b["ticker"] for b in brief])

    monkeypatch.setattr(vet, "_run_vet", fake_run_vet)
    tickers = [f"T{i}" for i in range(12)]
    cands = _cands(tickers)
    note = vet_candidates(cands, _cfg(tmp_path, batch_size=5),
                          progress=lambda *_: None)
    assert sorted(len(c) for c in calls) == [2, 5, 5]   # 12 -> 5+5+2
    assert all(c.get("vet_score") == 7.0 for c in cands)
    assert note == "ok: verdicts for 12/12"


def test_one_failed_batch_keeps_the_rest(tmp_path, monkeypatch):
    def fake_run_vet(prompt, brief, *a, **k):
        if brief[0]["ticker"] == "T0":       # first batch dies
            return None, "failed after 2 attempts: boom"
        return _ok_result([b["ticker"] for b in brief])

    monkeypatch.setattr(vet, "_run_vet", fake_run_vet)
    cands = _cands([f"T{i}" for i in range(10)])
    note = vet_candidates(cands, _cfg(tmp_path, batch_size=5),
                          progress=lambda *_: None)
    judged = [c for c in cands if c.get("vet_score") is not None]
    assert len(judged) == 5                  # blast radius = one batch, not the run
    assert "1/2 batches failed" in note


def test_single_batch_uses_one_call(tmp_path, monkeypatch):
    calls = []

    def fake_run_vet(prompt, brief, *a, **k):
        calls.append(len(brief))
        return _ok_result([b["ticker"] for b in brief])

    monkeypatch.setattr(vet, "_run_vet", fake_run_vet)
    cands = _cands(["A", "B", "C"])
    vet_candidates(cands, _cfg(tmp_path, batch_size=5), progress=lambda *_: None)
    assert calls == [3]


# ---- quota budget guard ----

def test_quota_block_active_then_expires(monkeypatch):
    budget.record_quota_hit("session limit · resets 5:40am")
    assert "quota hit" in budget.quota_block({})
    # fast-forward past the cooloff
    import time as _time
    monkeypatch.setattr(_time, "time", lambda: _time.monotonic() + 10 * 3600)
    monkeypatch.setattr(budget.time, "time", lambda: budget._last_hit["ts"] + 46 * 60)
    assert budget.quota_block({"budget": {"cooloff_minutes": 45}}) is None


def test_vet_skips_during_cooloff(tmp_path, monkeypatch):
    budget.record_quota_hit("session limit")
    called = []
    monkeypatch.setattr(vet, "_run_vet",
                        lambda *a, **k: called.append(1) or _ok_result(["A"]))
    cands = _cands(["A"])
    note = vet_candidates(cands, _cfg(tmp_path), progress=lambda *_: None)
    assert not called                        # no attempt burned
    assert note.startswith("skipped: Claude quota hit")


def test_quota_error_records_hit():
    import json

    import pytest

    from scanner.analyze import ClaudeQuotaError, parse_claude_output
    with pytest.raises(ClaudeQuotaError):
        parse_claude_output(json.dumps(
            {"is_error": True, "result": "You've hit your session limit"}))
    assert budget.quota_block({}) is not None
