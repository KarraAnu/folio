"""Reddit via public RSS feeds.

Reddit blocks its unauthenticated JSON API (403) from most non-browser clients,
but the RSS endpoints remain open with a tight rate limit (~1 req / few seconds),
so requests are paced and 429s retried after the advertised reset. RSS carries no
score/comment counts, so engagement is flat and recency drives ranking. For
engagement data, switch to the official OAuth API (requires app credentials).
"""
import calendar
import re
import time
from datetime import datetime, timezone

import feedparser
import httpx

from ..db import Item

USER_AGENT = "media-stock-scanner:v0.1 (personal research tool)"
_TAG_RE = re.compile(r"<[^>]+>")
PACE_SECONDS = 2.5


def _get_feed(client: httpx.Client, url: str) -> str | None:
    for _ in range(3):
        resp = client.get(url)
        if resp.status_code == 429:
            wait = float(resp.headers.get("x-ratelimit-reset", 5)) + 1
            time.sleep(wait)
            continue
        resp.raise_for_status()
        return resp.text
    return None


def fetch(cfg: dict) -> list[Item]:
    items: list[Item] = []
    limit = cfg["reddit"]["posts_per_subreddit"]
    with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=20, follow_redirects=True) as client:
        for i, sub in enumerate(cfg["reddit"]["subreddits"]):
            if i:
                time.sleep(PACE_SECONDS)
            url = f"https://www.reddit.com/r/{sub}/hot.rss?limit={limit}"
            try:
                text = _get_feed(client, url)
            except httpx.HTTPError as e:
                print(f"  reddit r/{sub}: fetch failed ({e})")
                continue
            if text is None:
                print(f"  reddit r/{sub}: rate-limited after retries, skipping")
                continue
            parsed = feedparser.parse(text)
            for entry in parsed.entries:
                title = entry.get("title")
                ext_id = entry.get("id", "")
                if not title or not ext_id:
                    continue
                published = None
                ts = entry.get("updated_parsed") or entry.get("published_parsed")
                if ts:
                    published = datetime.fromtimestamp(
                        calendar.timegm(ts), tz=timezone.utc).isoformat()
                body = _TAG_RE.sub(" ", entry.get("summary", ""))
                items.append(Item(
                    source=f"reddit/{sub}",
                    external_id=ext_id,
                    title=title,
                    body=body[:1500],
                    url=entry.get("link", ""),
                    engagement=1.0,  # RSS exposes no score/comments
                    published_at=published,
                ))
    return items
