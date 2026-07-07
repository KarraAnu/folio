import time

import scanner.pipeline as pipeline
from scanner.app import Api
from scanner.dashboard import dashboard_html


def test_cli_scan_delegates(monkeypatch):
    called = {}

    def fake_run_scan(cfg, conn, progress=print, dry_run=False):
        called["hit"] = True
        called["dry_run"] = dry_run
        return 1

    monkeypatch.setattr(pipeline, "run_scan", fake_run_scan)
    from click.testing import CliRunner

    from scanner.cli import main
    # cli imports run_scan inside the command, so patching the module attr works
    result = CliRunner().invoke(main, ["scan", "--dry-run"])
    assert result.exit_code == 0, result.output
    assert called == {"hit": True, "dry_run": True}


def test_api_get_data_shape():
    data = Api().get_data()
    assert set(data) >= {"runs", "candidates", "leaderboard", "generated"}
    assert isinstance(data["candidates"], list)


def test_api_run_scan_sets_running_and_spawns(monkeypatch):
    api = Api()

    def slow_scan(cfg, conn, progress=print, dry_run=False):
        time.sleep(0.2)  # keep the worker alive long enough to observe running=True

    monkeypatch.setattr(pipeline, "run_scan", slow_scan)
    assert api.get_status() == {"running": False}
    out = api.run_scan()
    assert out["started"] is True
    assert api.get_status() == {"running": True}
    # a second call is rejected while running
    assert api.run_scan()["started"] is False
    for _ in range(50):  # wait for the worker to finish, then flag clears
        if not api.get_status()["running"]:
            break
        time.sleep(0.05)
    assert api.get_status() == {"running": False}


def test_open_url_uses_webbrowser(monkeypatch):
    opened = {}
    monkeypatch.setattr("scanner.app.webbrowser.open", lambda u: opened.setdefault("u", u))
    assert Api().open_url("https://finance.yahoo.com/quote/AAPL") is True
    assert opened["u"].endswith("AAPL")


def test_app_shell_fetches_live_static_bakes():
    shell = dashboard_html(None)
    assert "const BAKED = null;" in shell
    static = dashboard_html({"runs": [], "candidates": [], "leaderboard": [], "generated": "x"})
    assert '"candidates": []' in static


def test_ticker_links_to_yahoo():
    # the render JS builds Yahoo quote links from tickers
    assert "finance.yahoo.com/quote/" in dashboard_html(None)
