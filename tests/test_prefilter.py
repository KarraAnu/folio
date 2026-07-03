from datetime import datetime, timedelta, timezone

from scanner.db import Item
from scanner.prefilter import shortlist, spiking_terms, term_doc_counts


def make_item(title: str, source: str = "test", engagement: float = 10.0,
              hours_old: float = 1.0, ext_id: str | None = None) -> Item:
    return Item(
        source=source,
        external_id=ext_id or title,
        title=title,
        body="",
        url=f"https://example.com/{(ext_id or title).replace(' ', '-')}",
        engagement=engagement,
        published_at=(datetime.now(timezone.utc) - timedelta(hours=hours_old)).isoformat(),
    )


CFG = {"prefilter": {"shortlist_size": 10, "recency_half_life_hours": 36}}


def test_near_duplicate_titles_suppressed():
    items = [
        make_item("Apple launches revolutionary augmented reality headset today"),
        make_item("Apple launches revolutionary augmented reality headset this morning"),
        make_item("Completely different story about semiconductors and machinery"),
    ]
    out = shortlist(items, CFG)
    assert len(out) == 2


def test_engagement_ranks_within_source():
    items = [
        make_item("low engagement story about topic alpha", engagement=2),
        make_item("high engagement story about topic beta", engagement=500),
    ]
    out = shortlist(items, CFG)
    assert out[0].title.startswith("high engagement")


def test_stale_items_rank_below_fresh():
    items = [
        make_item("fresh story about quantum computing hardware", hours_old=1),
        make_item("stale story about fusion energy breakthrough", hours_old=200),
    ]
    out = shortlist(items, CFG)
    assert out[0].title.startswith("fresh")


def test_term_doc_counts_ignores_stopwords_and_short_words():
    counts = term_doc_counts([
        make_item("Robotics stocks rally on AI news"),
        make_item("Robotics demand accelerating"),
    ])
    assert counts.get("robotics") == 2
    assert "stocks" not in counts  # stopword
    assert "on" not in counts      # too short


def test_spiking_terms_needs_min_count_and_ratio():
    counts = {"photonics": 8, "rare": 2, "steady": 6}
    baseline = {"steady": 6.0}  # steady is at baseline; photonics/rare are new
    spikes = spiking_terms(counts, baseline)
    terms = [t for t, _, _ in spikes]
    assert "photonics" in terms   # 8 / (0+1) = 8x
    assert "rare" not in terms    # below min_count of 3
    assert "steady" not in terms  # 6 / 7 < 2x


def test_velocity_boosts_spiking_items():
    baseline = {"boring": 20.0}
    items = [
        make_item("boring boring recap nothing changed whatsoever", engagement=50),
        make_item("neuromorphic chips suddenly everywhere in datacenters", engagement=50),
        make_item("neuromorphic chips land first commercial deployment", engagement=50),
        make_item("neuromorphic computing startups see record orders", engagement=50),
    ]
    out = shortlist(items, CFG, baseline)
    assert "neuromorphic" in out[0].title
