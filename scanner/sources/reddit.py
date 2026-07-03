"""Reddit fetcher.

Preferred path: official OAuth API (app-only client_credentials grant) — full post
data including scores/comments, 100 req/min. Requires REDDIT_CLIENT_ID and
REDDIT_CLIENT_SECRET in .env (create a "script" app at reddit.com/prefs/apps).

Fallback: public RSS feeds — no score/comment counts, but feed position in the
"hot" listing is used as an engagement proxy. Tight rate limit (~1 req / few
seconds) handled by pacing + retry on 429.
"""
import calendar
import os
import re
import time
from datetime import datetime, timezone

import feedparser
import httpx

from ..db import Item

USER_AGENT = "media-stock-scanner:v0.1 (personal research tool)"
_TAG_RE = re.compile(r"<[^>]+>")
PACE_SECONDS = 2.5

# recurring sticky/meta threads carry no idea signal; RSS can't see the sticky
# flag, so filter by title pattern
_META_THREAD_RE = re.compile(
    r"rate my portfolio|daily discussion|weekend discussion|what are your moves"
    r"|megathread|daily general discussion",
    re.I,
)


def fetch(cfg: dict) -> list[Item]:
    client_id = os.environ.get("REDDIT_CLIENT_ID")
    client_secret = os.environ.get("REDDIT_CLIENT_SECRET")
    if client_id and client_secret:
        try:
            return _fetch_oauth(cfg, client_id, client_secret)
        except httpx.HTTPError as e:
            print(f"  reddit: OAuth path failed ({e}); falling back to RSS")
    else:
        print("  reddit: no REDDIT_CLIENT_ID/SECRET in .env — RSS fallback (hot-rank as engagement proxy)")
    return _fetch_rss(cfg)


# --- OAuth path -------------------------------------------------------------

def _fetch_oauth(cfg: dict, client_id: str, client_secret: str) -> list[Item]:
    with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=20) as client:
        tok = client.post(
            "https://www.reddit.com/api/v1/access_token",
            data={"grant_type": "client_credentials"},
            auth=(client_id, client_secret),
        )
        tok.raise_for_status()
        token = tok.json()["access_token"]
        client.headers["Authorization"] = f"Bearer {token}"

        items: list[Item] = []
        limit = cfg["reddit"]["posts_per_subreddit"]
        for sub in cfg["reddit"]["subreddits"]:
            resp = client.get(f"https://oauth.reddit.com/r/{sub}/hot", params={"limit": limit})
            if resp.status_code != 200:
                print(f"  reddit r/{sub}: HTTP {resp.status_code}")
                continue
            for child in resp.json().get("data", {}).get("children", []):
                d = child.get("data", {})
                if d.get("stickied") or not d.get("title"):
                    continue
                published = datetime.fromtimestamp(d.get("created_utc", 0), tz=timezone.utc)
                items.append(Item(
                    source=f"reddit/{sub}",
                    external_id=d["id"],
                    title=d["title"],
                    body=(d.get("selftext") or "")[:1500],
                    url=f"https://www.reddit.com{d.get('permalink', '')}",
                    engagement=float(d.get("score", 0)) + 2.0 * float(d.get("num_comments", 0)),
                    published_at=published.isoformat(),
                ))
        return items


# --- RSS fallback -----------------------------------------------------------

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


def _fetch_rss(cfg: dict) -> list[Item]:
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
            n_entries = len(parsed.entries)
            for rank, entry in enumerate(parsed.entries):
                title = entry.get("title")
                ext_id = entry.get("id", "")
                if not title or not ext_id or _META_THREAD_RE.search(title):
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
                    # RSS exposes no score/comments, but feed order IS reddit's
                    # "hot" ranking — use rank as an engagement proxy
                    engagement=float(n_entries - rank),
                    published_at=published,
                ))
    return items
