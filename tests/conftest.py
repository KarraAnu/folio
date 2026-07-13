import pytest

import scanner.budget as budget
import scanner.db as sdb


@pytest.fixture(autouse=True)
def _isolated_db(tmp_path, monkeypatch):
    """No test may touch the real scanner.db. The llm_calls ledger writes via
    db.DB_PATH from deep inside vet/analyze, so a test that never opens a
    connection itself can still write — isolate every test by default."""
    monkeypatch.setattr(sdb, "DB_PATH", tmp_path / "isolated-test.db")


@pytest.fixture(autouse=True)
def _fresh_budget():
    """The quota guard keeps in-process state; one test tripping it must not
    make later tests skip their LLM stages."""
    budget.reset()
    yield
    budget.reset()
