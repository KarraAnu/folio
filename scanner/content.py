"""Deep-fetch content for the top shortlisted items before analysis:
top comments for Reddit (OAuth only) and Hacker News, article body text for
news/RSS links. Mutates item.body in place; failures are silently skipped —
this stage only ever adds context.
"""
import os
import re
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser

import httpx

from .db import Item

_WS_RE = re.compile(r"\s+")


class _ParagraphExtractor(HTMLParser):
    """Collects text inside <p> tags, ignoring script/style."""

    def __init__(self):
        super().__init__()
        self._in_p = 0
        self._skip = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "p":
            self._in_p += 1
        elif tag in ("script", "style", "noscript"):
            self._skip += 1

    def handle_endtag(self, tag):
        if tag == "p":
            self._in_p = max(0, self._in_p - 1)
        elif tag in ("script", "style", "noscript"):
            self._skip = max(0, self._skip - 1)

    def handle_data(self, data):
        if self._in_p and not self._skip:
            self.parts.append(data)


def extract_article_text(html: str, max_chars: int) -> str:
    p = _ParagraphExtractor()
    try:
        p.feed(html)
    except Exception:
        return ""
    text = _WS_RE.sub(" ", " ".join(p.parts)).strip()
    return text[:max_chars]


def _fetch_article(client: httpx.Client, url: str, max_chars: int) -> str:
    try:
        resp = client.get(url)
        if resp.status_code != 200 or "html" not in resp.headers.get("content-type", ""):
            return ""
        return extract_article_text(resp.text, max_chars)
    except httpx.HTTPError:
        return ""


def _fetch_hn_comments(client: httpx.Client, story_id: str, n: int = 4) -> list[str]:
    try:
        resp = client.get(
            "https://hn.algolia.com/api/v1/search",
            params={"tags": f"comment,story_{story_id}", "hitsPerPage": n},
        )
        resp.raise_for_status()
        out = []
        for hit in resp.json().get("hits", []):
            text = _WS_RE.sub(" ", re.sub(r"<[^>]+>", " ", hit.get("comment_text") or "")).strip()
            if text:
                out.append(text[:400])
        return out
    except httpx.HTTPError:
        return []


def _reddit_token(client: httpx.Client) -> str | None:
    cid = os.environ.get("REDDIT_CLIENT_ID")
    secret = os.environ.get("REDDIT_CLIENT_SECRET")
    if not (cid and secret):
        return None
    try:
        resp = client.post(
            "https://www.reddit.com/api/v1/access_token",
            data={"grant_type": "client_credentials"},
            auth=(cid, secret),
        )
        resp.raise_for_status()
        return resp.json()["access_token"]
    except httpx.HTTPError:
        return None


def _fetch_reddit_comments(client: httpx.Client, token: str, permalink_url: str,
                           n: int = 4) -> list[str]:
    path = permalink_url.replace("https://www.reddit.com", "")
    try:
        resp = client.get(
            f"https://oauth.reddit.com{path}.json",
            params={"limit": n, "sort": "top"},
            headers={"Authorization": f"Bearer {token}"},
        )
        resp.raise_for_status()
        payload = resp.json()
        out = []
        for child in payload[1].get("data", {}).get("children", [])[:n]:
            body = child.get("data", {}).get("body", "")
            if body:
                out.append(_WS_RE.sub(" ", body).strip()[:400])
        return out
    except (httpx.HTTPError, IndexError, KeyError):
        return []


def enrich_content(items: list[Item], cfg: dict):
    """Deepen the bodies of the top-N shortlisted items in place."""
    cc = cfg.get("content", {})
    top_n = cc.get("top_n", 30)
    max_chars = cc.get("max_chars", 1200)
    targets = items[:top_n]

    with httpx.Client(timeout=10, follow_redirects=True,
                      headers={"User-Agent": "media-stock-scanner/0.1"}) as client:
        token = _reddit_token(client)
        if token is None and any(t.source.startswith("reddit/") for t in targets):
            print("  content: reddit comments need REDDIT_CLIENT_ID/SECRET — skipping those")

        def fetch_extra(it: Item) -> str:
            if it.source.startswith("reddit/") and token:
                comments = _fetch_reddit_comments(client, token, it.url)
                if comments:
                    return "TOP COMMENTS: " + " || ".join(comments)
            elif it.source == "hackernews":
                comments = _fetch_hn_comments(client, it.external_id)
                if comments:
                    return "TOP COMMENTS: " + " || ".join(comments)
            elif it.source.startswith(("rss/", "fmp/news")) and it.url:
                text = _fetch_article(client, it.url, max_chars)
                # only useful if it adds substance beyond the existing snippet
                if len(text) > len(it.body) + 100:
                    return "ARTICLE EXCERPT: " + text
            return ""

        # httpx.Client is thread-safe; every fetch path fails soft
        with ThreadPoolExecutor(max_workers=8) as pool:
            extras = list(pool.map(fetch_extra, targets))

        enriched = 0
        for it, extra in zip(targets, extras):
            if extra:
                it.body = (it.body + " | " + extra)[:max_chars] if it.body else extra[:max_chars]
                enriched += 1
        print(f"  content: enriched {enriched}/{len(targets)} shortlisted items")
