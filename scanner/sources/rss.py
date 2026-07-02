import calendar
import hashlib
from datetime import datetime, timezone

import feedparser

from ..db import Item


def fetch(cfg: dict) -> list[Item]:
    items: list[Item] = []
    for feed_url in cfg["rss"]["feeds"]:
        parsed = feedparser.parse(feed_url)
        if parsed.bozo and not parsed.entries:
            print(f"  rss {feed_url}: parse failed ({parsed.bozo_exception})")
            continue
        feed_name = (parsed.feed.get("title") or feed_url)[:40]
        for entry in parsed.entries:
            title = entry.get("title")
            link = entry.get("link", "")
            if not title:
                continue
            ext_id = entry.get("id") or hashlib.sha1(link.encode()).hexdigest()
            published = None
            ts = entry.get("published_parsed") or entry.get("updated_parsed")
            if ts:
                published = datetime.fromtimestamp(calendar.timegm(ts), tz=timezone.utc).isoformat()
            summary = entry.get("summary", "")
            items.append(Item(
                source=f"rss/{feed_name}",
                external_id=ext_id,
                title=title,
                body=summary[:1500],
                url=link,
                engagement=1.0,  # RSS carries no engagement signal; recency drives its score
                published_at=published,
            ))
    return items
