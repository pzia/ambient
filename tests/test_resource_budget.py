import os

import pytest

from ambient import api, audio, crisp_server, jobs, resources, store
from ambient.config import Settings
from ambient.diagnostics import doctor


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    store.init()
    crisp_server.stop()
    yield
    crisp_server.stop()


class FakeProcess:
    def __init__(self, pid):
        self.pid = pid
        self.returncode = None

    def poll(self):
        return self.returncode


def test_budget_admission_and_release(monkeypatch):
    monkeypatch.setattr(resources, "budget_bytes", lambda: 100)
    first = resources.acquire("nano", 60)
    assert first is not None
    assert resources.acquire("2b", 50) is None
    assert resources.snapshot()["reserved_bytes"] == 60
    assert resources.snapshot()["processes"] == 1
    resources.release(first)
    second = resources.acquire("2b", 50)
    assert second is not None
    assert resources.snapshot()["reserved_bytes"] == 50
    resources.release(second)
    assert resources.snapshot()["processes"] == 0


def test_tiny_preemption_blocks_heavy_until_release(monkeypatch):
    monkeypatch.setattr(resources, "budget_bytes", lambda: 100)
    heavy = resources.acquire("nano", 80)
    assert heavy is not None
    assert not resources.can_acquire("tiny", 50)
    assert not resources.should_preempt()
    assert resources.acquire("tiny", 50) is None
    assert resources.should_preempt()
    assert resources.acquire("2b", 10) is None
    resources.release(heavy)
    tiny = resources.acquire("tiny", 50)
    assert tiny is not None
    assert not resources.should_preempt()
    nano = resources.acquire("nano", 50)
    assert nano is not None
    assert resources.acquire("2b", 10) is None
    resources.release(nano)
    resources.release(tiny)


def test_dead_process_is_pruned_and_rss_is_reported(monkeypatch):
    monkeypatch.setattr(resources, "budget_bytes", lambda: 100)
    reservation = resources.acquire("nano", 60)
    process = FakeProcess(os.getpid())
    resources.attach(reservation, process)
    report = resources.snapshot()
    assert report["processes"] == 1
    assert report["rss_bytes"] > 0
    assert set(report) == {
        "reserved_bytes",
        "rss_bytes",
        "budget_bytes",
        "processes",
        "preempt_requested",
        "over_budget",
    }
    process.returncode = 0
    assert resources.snapshot()["processes"] == 0
    assert resources.snapshot()["reserved_bytes"] == 0


def test_persistent_spawn_failure_releases_budget(monkeypatch):
    monkeypatch.setattr(resources, "budget_bytes", lambda: 100)
    monkeypatch.setattr(resources, "PERSISTENT_AS_BYTES", 60)
    monkeypatch.setattr(crisp_server, "_free_port", lambda: 12345)

    def fail(*args, **kwargs):
        raise OSError("injected")

    monkeypatch.setattr(crisp_server.sp, "Popen", fail)
    with pytest.raises(OSError, match="injected"):
        crisp_server.start("nano")
    assert resources.snapshot()["processes"] == 0
    assert resources.snapshot()["reserved_bytes"] == 0


def test_budget_busy_refuses_spawn(monkeypatch):
    monkeypatch.setattr(resources, "budget_bytes", lambda: 50)
    monkeypatch.setattr(resources, "PERSISTENT_AS_BYTES", 60)
    called = False

    def popen(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("spawn interdit")

    monkeypatch.setattr(crisp_server.sp, "Popen", popen)
    with pytest.raises(resources.ResourceBusy, match="RESOURCE_BUDGET"):
        crisp_server.start("nano")
    assert not called
    assert resources.snapshot()["processes"] == 0


def test_step_leaves_job_pending_when_budget_blocked(monkeypatch):
    monkeypatch.setattr(resources, "budget_bytes", lambda: 1)
    monkeypatch.setattr(jobs, "available", lambda *args: True)
    monkeypatch.setattr(jobs, "heavy", lambda: True)
    api.configure(Settings(profiles=["nano"], idle_seconds=0))
    audio.save(b"\x00\x01" * 160, "mic", 1)
    assert not jobs.step()
    with store.db() as d:
        assert d.execute("select state from jobs").fetchone()[0] == "pending"


def test_doctor_exposes_budget_and_admission(monkeypatch):
    monkeypatch.setattr(resources, "budget_bytes", lambda: 100)
    monkeypatch.setattr(jobs, "admission", lambda _: "OK")
    reservation = resources.acquire("nano", 80)
    assert reservation is not None
    report = doctor()
    assert report["heavy_admission"] == "RESOURCE_BUDGET"
    assert report["resource_budget"]["reserved_bytes"] == 80
    assert report["resource_budget"]["budget_bytes"] == 100
    assert report["resource_budget"]["processes"] == 1
    resources.release(reservation)


def test_suggest_profiles_respects_small_budget(monkeypatch):
    monkeypatch.setattr(jobs, "heavy", lambda: True)
    monkeypatch.setattr(
        jobs.psutil,
        "virtual_memory",
        lambda: type("M", (), {"total": 16 * 1024**3})(),
    )
    monkeypatch.setattr(resources, "budget_bytes", lambda: 4 * 1024**3)
    assert jobs.suggest_profiles() == ["tiny"]


def test_tiny_is_not_starved_on_small_machine(monkeypatch):
    monkeypatch.setattr(
        resources.psutil,
        "virtual_memory",
        lambda: type("M", (), {"total": 6 * 1024**3})(),
    )
    monkeypatch.setattr(resources, "budget_bytes", lambda: 6 * 1024**3 * 3 // 4)
    tiny = resources.acquire("tiny", resources.reservation_bytes("tiny"))
    assert tiny is not None
    assert tiny.reserved_bytes == resources.PREVIEW_AS_BYTES
    assert resources.acquire("nano", resources.reservation_bytes("nano")) is None
    resources.release(tiny)


def test_budget_formula_preserves_tiny_and_total_bounds():
    assert resources.budget_for_total(6 * 1024**3) == 6 * 1024**3 * 3 // 4
    assert resources.budget_for_total(512 * 1024**2) == 512 * 1024**2
    assert resources.budget_for_total(0) == 0
