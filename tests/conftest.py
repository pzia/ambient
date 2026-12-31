import pytest

from ambient import resources


@pytest.fixture(autouse=True)
def isolate_resource_budget(monkeypatch):
    resources._reset()
    original_budget = resources.budget_bytes
    monkeypatch.setattr(
        resources,
        "budget_bytes",
        lambda: max(original_budget(), 32 * 1024**3),
    )
    yield
    resources._reset()
