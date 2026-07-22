"""Standalone desktop app: a native window (pywebview) rendering the dashboard,
with a Run Scan button that drives the full pipeline in a background thread and
streams progress into the page. Local only — nothing is served on the network.
"""
import json
import threading
import webbrowser

from . import db
from .cancel import CancelToken
from .config import load_config
from .dashboard import build_data, dashboard_html


class Api:
    """Methods here are callable from the page as pywebview.api.<name>()."""

    def __init__(self):
        self._window = None
        self._running = False
        self._cancel = None

    def set_window(self, window):
        self._window = window

    # --- data ---
    def get_data(self):
        # fresh connection per call — SQLite objects aren't shared across threads
        conn = db.connect()
        try:
            return build_data(conn)
        finally:
            conn.close()

    def get_status(self):
        return {"running": self._running}

    def abort(self):
        """Cancel whatever is running (scan or holdings eval); kills any live
        claude -p process so token burn stops immediately."""
        if self._cancel:
            self._cancel.cancel()
            return {"aborted": True}
        return {"aborted": False, "reason": "nothing running"}

    def open_url(self, url: str):
        webbrowser.open(url)
        return True

    # --- holdings (Phase 2) ---
    def get_holdings(self):
        conn = db.connect()
        try:
            return {"holdings": db.get_holdings(conn),
                    "evals": db.latest_holding_evals(conn),
                    "watch": {r["ticker"]: r["flags"]
                              for r in db.holdings_watch(conn)},
                    "earnings": db.earnings_dates(conn),
                    "perf": db.holdings_performance(conn),
                    "prices_at": next(iter(db.price_snapshot(conn).values()),
                                      {}).get("checked_at")}
        finally:
            conn.close()

    def save_holding(self, ticker, qty, cost):
        conn = db.connect()
        try:
            db.set_holding(conn, ticker, float(qty),
                           float(cost) if cost not in (None, "") else None)
        finally:
            conn.close()
        return True

    def delete_holding(self, ticker):
        conn = db.connect()
        try:
            db.delete_holding(conn, ticker)
        finally:
            conn.close()
        return True

    def import_holdings(self, text):
        from .holdings import parse_import
        conn = db.connect()
        try:
            rows = parse_import(text)
            for t, qty, cost in rows:
                db.set_holding(conn, t, qty, cost)
        finally:
            conn.close()
        return {"imported": len(rows)}

    def evaluate_holdings(self):
        if self._running:
            return {"started": False, "reason": "busy"}
        self._running = True
        self._cancel = CancelToken()
        threading.Thread(target=self._holdings_worker, daemon=True).start()
        return {"started": True}

    def _holdings_worker(self):
        from .cancel import ScanAborted
        from .holdings import evaluate_holdings
        ok = True
        conn = db.connect()
        try:
            evaluate_holdings(conn, load_config(), progress=self._push,
                              cancel=self._cancel)
        except ScanAborted:
            self._push("evaluation aborted")
            ok = False
        except Exception as e:  # noqa: BLE001
            self._push(f"holdings error: {e}")
            ok = False
        finally:
            conn.close()
            self._running = False
            self._cancel = None
            if self._window:
                self._window.evaluate_js(f"holdingsDone({json.dumps(ok)})")

    def get_dossier(self, ticker):
        """Everything known about one ticker, cross-run (v5 entity view)."""
        from .dossier import build_dossier
        conn = db.connect()
        try:
            return build_dossier(conn, ticker)
        finally:
            conn.close()

    # --- insider channel (v4) ---
    def get_insider(self):
        conn = db.connect()
        try:
            return {"rows": db.latest_insider_batch(conn)}
        finally:
            conn.close()

    def scan_insider(self):
        if self._running:
            return {"started": False, "reason": "busy"}
        self._running = True
        self._cancel = CancelToken()
        threading.Thread(target=self._insider_worker, daemon=True).start()
        return {"started": True}

    def _insider_worker(self):
        from .cancel import ScanAborted
        from .insider import scan_insider
        ok = True
        conn = db.connect()
        try:
            scan_insider(conn, load_config(), progress=self._push,
                         cancel=self._cancel)
        except ScanAborted:
            self._push("insider scan aborted")
            ok = False
        except Exception as e:  # noqa: BLE001
            self._push(f"insider scan error: {e}")
            ok = False
        finally:
            conn.close()
            self._running = False
            self._cancel = None
            if self._window:
                self._window.evaluate_js(f"insiderDone({json.dumps(ok)})")

    # --- v6 sweep / judgment ---
    def get_pending(self):
        conn = db.connect()
        try:
            return {"pending": db.get_pending(conn)}
        finally:
            conn.close()

    # --- theme catalog (v7) ---
    def get_themes(self):
        conn = db.connect()
        try:
            from . import themes as themes_mod
            if not conn.execute("SELECT 1 FROM theme_catalog LIMIT 1").fetchone():
                themes_mod.seed_default_themes(conn, progress=self._push)
            return {"themes": db.themes_with_members(conn),
                    "suggested": themes_mod.suggested_themes(conn),
                    "prices_at": next(iter(db.price_snapshot(conn).values()),
                                      {}).get("checked_at")}
        finally:
            conn.close()

    def create_theme(self, name, description="", keywords=""):
        conn = db.connect()
        try:
            return {"id": db.create_theme(conn, name, description, keywords, "user")}
        finally:
            conn.close()

    def delete_theme(self, theme_id):
        conn = db.connect()
        try:
            db.delete_theme(conn, int(theme_id)); return {"ok": True}
        finally:
            conn.close()

    def add_theme_member(self, theme_id, ticker):
        conn = db.connect()
        try:
            db.add_theme_member(conn, int(theme_id), ticker, "user"); return {"ok": True}
        finally:
            conn.close()

    def remove_theme_member(self, theme_id, ticker):
        conn = db.connect()
        try:
            db.remove_theme_member(conn, int(theme_id), ticker); return {"ok": True}
        finally:
            conn.close()

    def find_theme_members(self, theme_id):
        """LLM member-finder — quick (one call), runs inline."""
        conn = db.connect()
        try:
            from . import themes as themes_mod
            added = themes_mod.find_theme_members(conn, int(theme_id),
                                                  load_config(), progress=self._push)
            return {"added": added}
        finally:
            conn.close()

    def judge_theme(self, theme_id):
        """Judge all members of a theme — long-running, uses the worker."""
        self._theme_id = int(theme_id)
        return self._start(self._theme_judge_worker)

    def _theme_judge_worker(self):
        from . import themes as themes_mod
        ok = True
        conn = db.connect()
        try:
            ok = themes_mod.judge_theme(conn, self._theme_id, load_config(),
                                        progress=self._push,
                                        cancel=self._cancel) is not None
        except Exception as e:  # noqa: BLE001
            self._push(f"theme judgment error: {e}")
            ok = False
        finally:
            conn.close()
            self._running = False
            self._cancel = None
            if self._window:
                self._window.evaluate_js(f"judgeDone({json.dumps(ok)})")

    def refresh_prices(self):
        """Free spot-price refresh for judged names (no quota, runs inline)."""
        conn = db.connect()
        try:
            from .prices import refresh_prices
            n = refresh_prices(conn, progress=self._push)
            from .dashboard import write_dashboard
            write_dashboard(conn)
            return {"refreshed": n}
        finally:
            conn.close()

    def run_sweep(self):
        return self._start(self._sweep_worker)

    def run_judgment(self, tickers=None):
        if isinstance(tickers, str):
            tickers = tickers.replace(",", " ").split()
        self._manual_tickers = tickers or None
        return self._start(self._judge_worker)

    def _start(self, worker):
        if self._running:
            return {"started": False, "reason": "busy"}
        self._running = True
        self._cancel = CancelToken()
        threading.Thread(target=worker, daemon=True).start()
        return {"started": True}

    def _sweep_worker(self):
        from .sweep import run_sweep
        ok = True
        conn = db.connect()
        try:
            ok = run_sweep(load_config(), conn, progress=self._push,
                           cancel=self._cancel) is not None
        except Exception as e:  # noqa: BLE001
            self._push(f"sweep error: {e}")
            ok = False
        finally:
            conn.close()
            self._running = False
            self._cancel = None
            if self._window:
                self._window.evaluate_js(f"sweepDone({json.dumps(ok)})")

    def _judge_worker(self):
        from .judgment import run_judgment
        ok = True
        conn = db.connect()
        try:
            ok = run_judgment(load_config(), conn, progress=self._push,
                              cancel=self._cancel,
                              tickers=getattr(self, "_manual_tickers", None)
                              ) is not None
        except Exception as e:  # noqa: BLE001
            self._push(f"judgment error: {e}")
            ok = False
        finally:
            conn.close()
            self._running = False
            self._cancel = None
            self._manual_tickers = None
            if self._window:
                self._window.evaluate_js(f"judgeDone({json.dumps(ok)})")

    # --- actions ---
    def run_scan(self):
        if self._running:
            return {"started": False, "reason": "a scan is already running"}
        self._running = True
        self._cancel = CancelToken()
        threading.Thread(target=self._scan_worker, daemon=True).start()
        return {"started": True}

    def _push(self, line: str):
        """Send one progress line to the page. "@stage x" lines drive the
        progress strip instead of the log."""
        if not self._window:
            return
        line = str(line)
        if line.startswith("@stage "):
            self._window.evaluate_js(f"setStage({json.dumps(line[7:])})")
            return
        self._window.evaluate_js(f"appendLog({json.dumps(line)})")

    def _scan_worker(self):
        from .pipeline import run_scan
        ok = True
        conn = db.connect()
        try:
            # aborts are handled inside run_scan (marks the run aborted)
            run_scan(load_config(), conn, progress=self._push, cancel=self._cancel)
        except Exception as e:  # noqa: BLE001 — surface any failure to the UI, don't crash the app
            self._push(f"scan error: {e}")
            ok = False
        finally:
            conn.close()
            self._running = False
            self._cancel = None
            if self._window:
                self._window.evaluate_js(f"scanDone({json.dumps(ok)})")


def launch():
    import webview  # imported here so `scanner --help` etc. don't require the GUI dep

    api = Api()
    window = webview.create_window(
        "Media Stock Scanner",
        html=dashboard_html(None),  # app shell — fetches live via the bridge
        js_api=api,
        width=1400,
        height=920,
    )
    api.set_window(window)
    webview.start()  # blocks on the main thread until the window closes
