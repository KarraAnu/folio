"""Claude-quota budget guard.

Hard session limits are the #1 operational failure: once one call hits the
limit, every later call in the same window fails too — and the pipeline used
to keep burning attempts stage after stage. Any stage that spends LLM calls
checks `quota_block(cfg)` first and skips (with a persisted reason) while the
cooloff is active.

In-process state is enough: a scan/eval is one process, and a fresh process's
first call fails fast anyway if the limit is still up.
"""
import time

_last_hit = {"ts": 0.0, "msg": ""}


def record_quota_hit(msg: str):
    _last_hit["ts"] = time.time()
    _last_hit["msg"] = str(msg)


def quota_block(cfg: dict) -> str | None:
    """Reason to skip LLM work right now, or None if clear."""
    if not _last_hit["ts"]:
        return None
    cooloff = cfg.get("budget", {}).get("cooloff_minutes", 45) * 60
    age = time.time() - _last_hit["ts"]
    if age < cooloff:
        return (f"Claude quota hit {int(age / 60)}m ago "
                f"({_last_hit['msg'][:100]}) — skipping to save attempts")
    return None


def reset():
    """Test hook / manual clear."""
    _last_hit["ts"] = 0.0
    _last_hit["msg"] = ""
