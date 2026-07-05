"""Standalone desktop app: a native window (pywebview) rendering the dashboard,
with a Run Scan button that drives the full pipeline in a background thread and
streams progress into the page. Local only — nothing is served on the network.
"""
import json
import threading
import webbrowser

from . import db
from .config import load_config
from .dashboard import build_data, dashboard_html


class Api:
    """Methods here are callable from the page as pywebview.api.<name>()."""

    def __init__(self):
        self._window = None
        self._running = False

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

    def open_url(self, url: str):
        webbrowser.open(url)
        return True

    # --- actions ---
    def run_scan(self):
        if self._running:
            return {"started": False, "reason": "a scan is already running"}
        self._running = True
        threading.Thread(target=self._scan_worker, daemon=True).start()
        return {"started": True}

    def _push(self, line: str):
        """Send one progress line to the page."""
        if self._window:
            self._window.evaluate_js(f"appendLog({json.dumps(str(line))})")

    def _scan_worker(self):
        from .pipeline import run_scan
        ok = True
        conn = db.connect()
        try:
            run_scan(load_config(), conn, progress=self._push)
        except Exception as e:  # noqa: BLE001 — surface any failure to the UI, don't crash the app
            self._push(f"scan error: {e}")
            ok = False
        finally:
            conn.close()
            self._running = False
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
