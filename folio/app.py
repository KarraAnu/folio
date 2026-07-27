"""Native desktop window (pywebview) — the same page the server renders.

Local only; nothing is bound to the network. Long work runs on a background
thread so the window stays responsive, and progress is streamed into the page.
"""
import threading
import traceback

from . import db as fdb
from .ui import PAGE


def _state(conn):
    from .web import build_state
    return build_state(conn)


class Api:
    """Callable from the page as pywebview.api.<name>()."""

    def __init__(self):
        self._window = None
        self._busy = False

    def set_window(self, w):
        self._window = w

    def _push(self, line):
        if self._window:
            import json
            self._window.evaluate_js(f"progress({json.dumps(str(line))})")

    # ---- data ----
    def get_state(self):
        conn = fdb.connect()
        try:
            return _state(conn)
        finally:
            conn.close()

    # ---- actions ----
    def rebalance(self, no_llm=True):
        """Build + persist a target book. Runs inline (seconds) but streams progress."""
        if self._busy:
            return {"error": "already running"}
        self._busy = True
        conn = fdb.connect()
        try:
            from . import evaluate, gate, portfolio
            from .data import Panel
            self._push("loading panel…")
            p = Panel(conn)
            d = p.calendar[-1]
            self._push(f"building target book for {d}…")
            rows = portfolio.build_target(p, d)
            if not rows:
                return {"error": "not enough data — run `folio sync`"}
            gate.apply_deterministic(p, rows, d)
            rid = fdb.start_rebalance(conn, d, kind="live")
            if not no_llm:
                gate.llm_veto(rows, p, d, conn=conn, rebalance_id=rid,
                              progress=self._push)
            fdb.put_targets(conn, rid, rows)
            kept = evaluate.record_paper(conn, rid, rows)
            self._push(f"saved rebalance #{rid} — {kept} paper positions")
            return {"id": rid, "n": len(rows), "kept": kept}
        except Exception as e:  # noqa: BLE001
            self._push("error: " + traceback.format_exc(limit=2))
            return {"error": str(e)}
        finally:
            self._busy = False
            conn.close()

    def mark(self):
        conn = fdb.connect()
        try:
            from . import evaluate
            from .data import Panel
            return evaluate.mark_paper(conn, Panel(conn)) or {"error": "no paper book"}
        finally:
            conn.close()


def launch(width=1280, height=880):
    import webview  # imported lazily so the CLI doesn't require the GUI dep

    api = Api()
    window = webview.create_window("folio", html=PAGE, js_api=api,
                                   width=width, height=height)
    api.set_window(window)
    webview.start()
