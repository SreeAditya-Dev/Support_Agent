"""Queue hand-off, offline: a fake Arq pool stands in for Redis."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from app import worker
from app.core import queue
from app.core.config import get_settings
from app.services import auto_triage as at

ORG, TICKET = uuid4(), uuid4()


class FakePool:
    def __init__(self, *, worker_alive: bool = True, fail: bool = False) -> None:
        self.worker_alive = worker_alive
        self.fail = fail
        self.jobs: list[tuple[tuple[object, ...], dict[str, object]]] = []

    async def exists(self, key: str) -> bool:
        if self.fail:
            raise ConnectionError("redis is down")
        assert key == queue.HEALTH_CHECK_KEY
        return self.worker_alive

    async def enqueue_job(self, *args: object, **kwargs: object) -> object:
        self.jobs.append((args, kwargs))
        return SimpleNamespace()


@pytest.fixture
def pool(monkeypatch: pytest.MonkeyPatch) -> FakePool:
    fake = FakePool()

    async def get_pool() -> FakePool:
        return fake

    monkeypatch.setattr(get_settings(), "triage_queue_enabled", True)
    monkeypatch.setattr(queue, "_get_pool", get_pool)
    return fake


async def test_a_live_worker_gets_one_job_per_ticket(pool: FakePool) -> None:
    assert await queue.enqueue_triage(ORG, TICKET) is True

    (args, kwargs), = pool.jobs
    assert args == (queue.TRIAGE_JOB, str(ORG), str(TICKET))
    assert kwargs["_job_id"] == f"triage:{TICKET}"  # a second enqueue is a no-op in Arq
    assert kwargs["_queue_name"] == queue.QUEUE_NAME


async def test_no_worker_heartbeat_means_the_caller_runs_it(pool: FakePool) -> None:
    pool.worker_alive = False

    assert await queue.enqueue_triage(ORG, TICKET) is False
    assert pool.jobs == []


async def test_a_redis_failure_means_the_caller_runs_it(pool: FakePool) -> None:
    pool.fail = True

    assert await queue.enqueue_triage(ORG, TICKET) is False


async def test_disabled_queue_never_connects(monkeypatch: pytest.MonkeyPatch) -> None:
    async def boom() -> None:
        raise AssertionError("must not connect")

    monkeypatch.setattr(get_settings(), "triage_queue_enabled", False)
    monkeypatch.setattr(queue, "_get_pool", boom)

    assert await queue.enqueue_triage(ORG, TICKET) is False


@pytest.mark.parametrize(("queued", "ran_inline"), [(True, False), (False, True)])
async def test_dispatch_runs_inline_only_when_the_queue_declined(
    monkeypatch: pytest.MonkeyPatch, queued: bool, ran_inline: bool
) -> None:
    inline: list[tuple[object, object]] = []

    async def enqueue(org_id: object, ticket_id: object) -> bool:
        return queued

    monkeypatch.setattr(at, "enqueue_triage", enqueue)
    monkeypatch.setattr(at, "schedule_inline", lambda o, t: inline.append((o, t)))

    await at.dispatch(ORG, TICKET)

    assert bool(inline) is ran_inline


async def test_the_worker_job_runs_the_same_pipeline(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[object, object]] = []

    async def run(org_id: object, ticket_id: object) -> None:
        seen.append((org_id, ticket_id))

    monkeypatch.setattr(at, "run_in_background", run)

    await worker.triage_ticket({}, str(ORG), str(TICKET))

    assert seen == [(ORG, TICKET)]


def test_worker_is_wired_to_the_same_queue_and_heartbeat_as_the_api() -> None:
    cfg = worker.WorkerSettings

    assert cfg.queue_name == queue.QUEUE_NAME
    assert cfg.health_check_key == queue.HEALTH_CHECK_KEY
    assert [f.name for f in cfg.functions] == [queue.TRIAGE_JOB]
    assert cfg.max_jobs == get_settings().worker_max_jobs
