from datetime import datetime, timezone

import httpx

from ..db import Item

API = "https://hn.algolia.com/api/v1/search"


def fetch(cfg: dict) -> list[Item]:
    items: list[Item] = []
    seen: set[str] = set()
    with httpx.Client(timeout=20) as client:
        for tags in ("front_page", "story"):
            for page in range(cfg["hackernews"]["pages"]):
                try:
                    resp = client.get(API, params={"tags": tags, "page": page})
                    resp.raise_for_status()
                except httpx.HTTPError as e:
                    print(f"  hackernews ({tags} p{page}): fetch failed ({e})")
                    continue
                for hit in resp.json().get("hits", []):
                    oid = hit.get("objectID")
                    if not oid or oid in seen or not hit.get("title"):
                        continue
                    seen.add(oid)
                    ts = hit.get("created_at_i", 0)
                    items.append(Item(
                        source="hackernews",
                        external_id=oid,
                        title=hit["title"],
                        body=(hit.get("story_text") or "")[:1500],
                        url=hit.get("url") or f"https://news.ycombinator.com/item?id={oid}",
                        engagement=float(hit.get("points") or 0) + 2.0 * float(hit.get("num_comments") or 0),
                        published_at=datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(),
                    ))
    return items
