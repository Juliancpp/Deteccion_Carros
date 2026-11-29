from datetime import datetime, timezone

import pytest

from app.media.clip_spool import ClipSpool
from app.media.clip_lifecycle import ClipLifecycle
from app.multicamera.durable_queue import DurableEventQueue


NOW = datetime(2026, 11, 27, tzinfo=timezone.utc)


@pytest.fixture
def lifecycle(tmp_path):
    obj = ClipLifecycle(
        ClipSpool(tmp_path / "spool")
    )

    obj.on_crossing(
        "e1", "A1", "s1",
        10, "INWARD", NOW,
    )

    return obj


@pytest.mark.parametrize("state", [
    "pending",
    "processing",
    "completed",
    "failed",
])
def test_admitted_event_preserved(lifecycle, state):
    result = lifecycle.reconcile_orphans(
        lambda _: state,
        lambda _: False,
    )

    assert result["preserved"] == 1
    assert result["released"] == 0


def test_historical_event_preserved(lifecycle):
    result = lifecycle.reconcile_orphans(
        lambda _: None,
        lambda _: True,
    )

    assert result["preserved"] == 1


def test_orphan_released(lifecycle):
    result = lifecycle.reconcile_orphans(
        lambda _: None,
        lambda _: False,
    )

    assert result["released"] == 1

    row = lifecycle.spool.get_reservation("e1")

    assert row["state"] == "RELEASED"
    assert row["seal_reason"] == "ORPHAN_NOT_ADMITTED"


def test_queue_error_preserves_reservation(lifecycle):
    def broken(_):
        raise OSError("Simulated database failure")

    result = lifecycle.reconcile_orphans(
        broken,
        lambda _: False,
    )

    assert result["errors"] == 1
    assert result["released"] == 0

    assert lifecycle.spool.get_reservation(
        "e1"
    )["state"] == "ACTIVE"


def test_store_error_preserves_reservation(lifecycle):
    def broken(_):
        raise OSError("Simulated store failure")

    result = lifecycle.reconcile_orphans(
        lambda _: None,
        broken,
    )

    assert result["errors"] == 1
    assert result["released"] == 0


def test_unknown_store_result_preserved(lifecycle):
    result = lifecycle.reconcile_orphans(
        lambda _: None,
        lambda _: None,
    )

    assert result["errors"] == 1
    assert result["released"] == 0


def test_reconciliation_is_idempotent(lifecycle):
    first = lifecycle.reconcile_orphans(
        lambda _: None,
        lambda _: False,
    )

    second = lifecycle.reconcile_orphans(
        lambda _: None,
        lambda _: False,
    )

    assert first["released"] == 1
    assert second["released"] == 0


def test_real_queue_preserves_completed_job(
    lifecycle, tmp_path
):
    inbox = DurableEventQueue(
        tmp_path / "inbox",
        buffer=None,
    )

    try:
        with inbox.connection() as conn:
            conn.execute("""
                INSERT INTO jobs(id, state)
                VALUES ('e1', 'completed')
            """)

        assert inbox.get_job_state("e1") == "completed"
        assert inbox.get_job_state("missing") is None

        result = lifecycle.reconcile_orphans(
            inbox.get_job_state,
            lambda _: False,
        )

        assert result["preserved"] == 1
        assert result["released"] == 0

    finally:
        inbox.close()
