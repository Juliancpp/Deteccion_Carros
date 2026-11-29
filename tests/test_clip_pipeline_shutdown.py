"""Failure isolation during durable pipeline shutdown."""

from unittest.mock import Mock

import pytest

from app.media.clip_pipeline import DurableClipPipeline


def build_pipeline():
    pipeline = object.__new__(DurableClipPipeline)

    pipeline.coordinator = Mock()
    pipeline.inbox = Mock()
    pipeline.repository = Mock()
    pipeline.lifecycle = Mock()
    pipeline.spool = Mock()
    pipeline.writer = Mock()
    pipeline.worker = Mock()
    pipeline.maintenance = Mock()

    pipeline.maintenance.stop.return_value = True
    pipeline.writer.stop.return_value = True
    pipeline.worker.stop.return_value = True
    pipeline.worker.drain.return_value = True

    pipeline.lifecycle.reconcile_orphans.return_value = {
        "errors": 0,
    }

    return pipeline


def test_clip_pipeline_clean_shutdown():
    pipeline = build_pipeline()

    assert pipeline.stop() is True

    pipeline.worker.drain.assert_called_once_with(
        timeout=180
    )
    pipeline.worker.stop.assert_called_once_with(
        timeout=30
    )
    pipeline.spool.stop_wal_keeper.assert_called_once()


@pytest.mark.parametrize(
    "component",
    ["maintenance", "writer", "worker"],
)
def test_clip_pipeline_stop_failure(component):
    pipeline = build_pipeline()

    getattr(pipeline, component).stop.side_effect = (
        RuntimeError("forced shutdown failure")
    )

    assert pipeline.stop() is False

    pipeline.maintenance.stop.assert_called_once()
    pipeline.writer.stop.assert_called_once()
    pipeline.worker.stop.assert_called_once()

    pipeline.spool.stop_wal_keeper.assert_not_called()

    if component != "worker":
        pipeline.lifecycle.reconcile_orphans.assert_not_called()


def test_clip_pipeline_sampling_failure():
    pipeline = build_pipeline()

    pipeline.coordinator.stop_clip_sampling.side_effect = (
        RuntimeError("sampling failure")
    )

    assert pipeline.stop() is False

    pipeline.maintenance.stop.assert_called_once()
    pipeline.writer.stop.assert_called_once()
    pipeline.worker.stop.assert_called_once()

    pipeline.lifecycle.reconcile_orphans.assert_not_called()
    pipeline.spool.stop_wal_keeper.assert_not_called()


def test_clip_pipeline_preserves_active_producers():
    pipeline = build_pipeline()

    assert pipeline.stop(
        drain=False,
        producers_stopped=False,
    ) is False

    pipeline.lifecycle.reconcile_orphans.assert_not_called()
    pipeline.worker.drain.assert_not_called()
    pipeline.worker.stop.assert_called_once()
    pipeline.spool.stop_wal_keeper.assert_not_called()


def test_clip_pipeline_drain_failure():
    pipeline = build_pipeline()

    pipeline.worker.drain.return_value = False

    assert pipeline.stop() is False

    pipeline.worker.stop.assert_called_once()
    pipeline.spool.stop_wal_keeper.assert_called_once()


def test_clip_pipeline_keeper_failure():
    pipeline = build_pipeline()

    pipeline.spool.stop_wal_keeper.side_effect = (
        RuntimeError("keeper failure")
    )

    assert pipeline.stop() is False


def test_clip_pipeline_stop_without_drain():
    pipeline = build_pipeline()

    assert pipeline.stop(drain=False) is True

    pipeline.lifecycle.reconcile_orphans.assert_not_called()
    pipeline.lifecycle.recover_interrupted.assert_not_called()
    pipeline.worker.drain.assert_not_called()

    pipeline.maintenance.stop.assert_called_once()
    pipeline.writer.stop.assert_called_once()
    pipeline.worker.stop.assert_called_once()
    pipeline.spool.stop_wal_keeper.assert_called_once()


def test_clip_pipeline_rejects_unsafe_drain():
    pipeline = build_pipeline()

    assert pipeline.stop(
        drain=True,
        producers_stopped=False,
    ) is False

    pipeline.lifecycle.reconcile_orphans.assert_not_called()
    pipeline.worker.drain.assert_not_called()
    pipeline.worker.stop.assert_called_once()
    pipeline.spool.stop_wal_keeper.assert_not_called()
