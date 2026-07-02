import math
import re
from datetime import datetime, timezone

from .db import Item

_WORD_RE = re.compile(r"[a-z0-9]+")

# terms too generic to signal anything in this corpus
STOPWORDS = {
    "this", "that", "with", "from", "have", "will", "your", "what", "when", "where",
    "about", "after", "before", "more", "most", "over", "under", "into", "than",
    "them", "they", "their", "there", "been", "being", "would", "could", "should",
    "stock", "stocks", "market", "markets", "shares", "company", "companies",
    "year", "years", "week", "month", "today", "just", "like", "make", "makes",
    "says", "said", "still", "here", "also", "amid", "news", "report", "reports",
    "reportedly", "announces", "announced", "launch", "launches", "first", "best",
    "million", "billion", "percent", "price", "wants", "gets", "goes", "back",
    "down", "against", "because", "every", "other", "some", "these", "those",
}


def _terms(text: str) -> set[str]:
    return {w for w in _WORD_RE.findall(text.lower())
            if len(w) > 3 and w not in STOPWORDS and not w.isdigit()}


def term_doc_counts(items: list[Item]) -> dict[str, int]:
    """How many items mention each term (titles only, one count per item)."""
    counts: dict[str, int] = {}
    for it in items:
        for t in _terms(it.title):
            counts[t] = counts.get(t, 0) + 1
    return counts


def spiking_terms(counts: dict[str, int], baseline: dict[str, float],
                  min_count: int = 3, top: int = 15) -> list[tuple[str, int, float]]:
    """Terms appearing notably more than their baseline average. Returns
    (term, count_now, spike_ratio) sorted by ratio."""
    spikes = []
    for term, now in counts.items():
        if now < min_count:
            continue
        ratio = now / (baseline.get(term, 0.0) + 1.0)
        if ratio >= 2.0:
            spikes.append((term, now, round(ratio, 1)))
    spikes.sort(key=lambda s: s[2], reverse=True)
    return spikes[:top]


def _title_key(title: str) -> frozenset[str]:
    return frozenset(_terms(title))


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


def shortlist(items: list[Item], cfg: dict,
              baseline: dict[str, float] | None = None) -> list[Item]:
    """Score by per-source-normalized engagement x recency, boosted when the
    title contains terms spiking vs the baseline of recent runs. Drop
    near-duplicate titles, keep the top N."""
    pf = cfg["prefilter"]
    baseline = baseline or {}
    counts = term_doc_counts(items)

    # per-item velocity: strongest spike ratio among its title terms, log-dampened
    def velocity(it: Item) -> float:
        ratios = [counts[t] / (baseline.get(t, 0.0) + 1.0)
                  for t in _terms(it.title) if counts.get(t, 0) >= 3]
        if not ratios or not baseline:
            return 0.0
        return min(1.0, math.log2(max(ratios)) / 4)  # ratio 16x -> full boost

    # normalize engagement within each source so Reddit scores don't drown out RSS
    max_by_source: dict[str, float] = {}
    for it in items:
        max_by_source[it.source] = max(max_by_source.get(it.source, 1.0), it.engagement)

    scored: list[tuple[float, Item]] = []
    for it in items:
        eng = math.log1p(it.engagement) / math.log1p(max_by_source[it.source])
        rec = _recency_weight(it.published_at, pf["recency_half_life_hours"])
        base = (0.3 + 0.7 * eng) * rec
        scored.append((base * (1.0 + velocity(it)), it))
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
