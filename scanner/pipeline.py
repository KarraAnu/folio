"""Legacy entry point. v6 split the old monolithic scan into two passes:

- sweep (scanner/sweep.py): every discovery channel walks the market, feeds
  the pending pool — deterministic, zero Claude quota, daily-schedulable.
- judgment (scanner/judgment.py): media theme extraction + pool selection +
  battery + bull/bear/judge — the deliberate, quota-spending pass.

`run_scan` remains as "do both" for the CLI and any old callers.
"""
from collections.abc import Callable

from .cancel import CancelToken
from .sources import fmp, hackernews, reddit, rss

SOURCES = {
    "reddit": reddit.fetch,
    "hackernews": hackernews.fetch,
    "rss": rss.fetch,
    "fmp": fmp.fetch,
}


def run_scan(cfg: dict, conn, progress: Callable[[str], None] = print,
             dry_run: bool = False, cancel: CancelToken | None = None) -> int | None:
    """Full pass: sweep then judgment. dry_run sweeps and previews the pool."""
    from . import db
    from .judgment import run_judgment
    from .sweep import run_sweep

    sweep_id = run_sweep(cfg, conn, progress=progress, cancel=cancel)
    if sweep_id is None:  # aborted
        return None
    if dry_run:
        progress("\n--- pending pool (top 30) ---")
        for p in db.get_pending(conn)[:30]:
            progress(f"  [{p['channel']:<9}] {p['ticker']:<6} "
                     f"{p['det_score'] or '?':<5} {p['why'][:90]}")
        return None
    return run_judgment(cfg, conn, progress=progress, cancel=cancel)
