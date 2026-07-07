import pytest

import scanner.budget as budget


@pytest.fixture(autouse=True)
def _fresh_budget():
    """The quota guard keeps in-process state; one test tripping it must not
    make later tests skip their LLM stages."""
    budget.reset()
    yield
    budget.reset()
