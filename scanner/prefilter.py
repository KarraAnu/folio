import math
import re
from datetime import datetime, timezone

from .db import Item

_WORD_RE = re.compile(r"[a-z0-9]+")


def _title_key(title: str) -> frozenset[str]:
    words = {w for w in _WORD_RE.findall(title.lower()) if len(w) > 3}
    return frozenset(words)


def _recency_weight(published_at: str | None, half_life_hours: float) -> float:
    if not published_at:
        return 0.5
    try:
        dt = datetime.fromisoformat(published_at.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return 0.5
    age_h = max(0.0, (datetime.now(timezone.utc) - dt).total_seconds() / 3600)
    return 0.5 ** (age_h / half_life_hours)


def shortlist(items: list[Item], cfg: dict) -> list[Item]:
    """Score by per-source-normalized engagement x recency, drop near-duplicate titles,
    keep the top N."""
    pf = cfg["prefilter"]

    # normalize engagement within each source so Reddit scores don't drown out RSS
    max_by_source: dict[str, float] = {}
    for it in items:
        max_by_source[it.source] = max(max_by_source.get(it.source, 1.0), it.engagement)

    scored: list[tuple[float, Item]] = []
    for it in items:
        eng = math.log1p(it.engagement) / math.log1p(max_by_source[it.source])
        rec = _recency_weight(it.published_at, pf["recency_half_life_hours"])
        scored.append(((0.3 + 0.7 * eng) * rec, it))
    scored.sort(key=lambda t: t[0], reverse=True)

    # near-duplicate title suppression (>=60% word overlap with a higher-ranked item)
    kept: list[Item] = []
    kept_keys: list[frozenset[str]] = []
    for _, it in scored:
        key = _title_key(it.title)
        dup = any(
            key and k and len(key & k) / max(len(key | k), 1) >= 0.6
            for k in kept_keys
        )
        if dup:
            continue
        kept.append(it)
        kept_keys.append(key)
        if len(kept) >= pf["shortlist_size"]:
            break
    return kept
