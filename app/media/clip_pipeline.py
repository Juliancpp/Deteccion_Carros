"""Orquestación del pipeline durable de video."""

from pathlib import Path
import logging

logger = logging.getLogger(__name__)

from app.media.clip_spool import ClipSpool
from app.media.clip_telemetry import ClipTelemetry
from app.media.clip_writer import AsyncClipWriter
from app.media.clip_lifecycle import ClipLifecycle
from app.media.clip_manifest import ClipManifest
from app.media.clip_processor import DurableClipProcessor
from app.media.clip_repository import ClipRepository
from app.media.clip_worker import DurableClipWorker
from app.media.clip_maintenance import ClipMaintenance
from app.media.clip_adapter import DurableClipAdapter


class DurableClipPipeline:
    def __init__(
        self,
        db_path,
        clips_dir,
        inbox,
        coordinator,
        spool_dir=None,
    ):
        self.inbox = inbox
        self.coordinator = coordinator

        if spool_dir is None:
            spool_dir = (
                Path(db_path).parent / "clip_spool"
            )

        self.spool = ClipSpool(spool_dir)
        self.telemetry = ClipTelemetry()

        self.repository = ClipRepository(db_path)
        self.lifecycle = ClipLifecycle(self.spool)
        self.manifest = ClipManifest(self.spool)
        self.writer = AsyncClipWriter(self.spool)

        self.processor = DurableClipProcessor(
            self.spool,
            self.manifest,
            self.writer,
            self.repository,
            clips_dir,
        )

        self.worker = DurableClipWorker(
            self.lifecycle,
            self.processor,
        )

        self.maintenance = ClipMaintenance(
            self.spool
        )

        self.adapter = DurableClipAdapter(
            self.spool,
            self.repository,
            self.worker,
        )

    def start(self):
        opened = self.spool.start_wal_keeper()

        try:
            return self._start_components()
        except BaseException:
            if (
                opened
                and not self.writer.stats()['running']
                and not self.worker.is_alive()
                and not (
                    self.maintenance.thread
                    and self.maintenance.thread.is_alive()
                )
            ):
                self.spool.stop_wal_keeper()
            raise

    def _start_components(self):
        recovery = self.lifecycle.reconcile_orphans(
            self.inbox.get_job_state,
            lambda event_id:
                self.repository.get_event(
                    event_id
                ) is not None,
        )

        if recovery["errors"]:
            raise RuntimeError(
                "No se pudo reconciliar el spool"
            )

        interrupted = (
            self.lifecycle.recover_interrupted()
        )

        self.coordinator.set_clip_writer(
            self.writer
        )

        self.coordinator.set_clip_lifecycle(
            self.lifecycle
        )

        try:
            self.writer.start()

            start_sampling = getattr(
                self.coordinator,
                "start_clip_sampling",
                None,
            )

            if start_sampling is not None:
                start_sampling(fps=5)

            self.worker.start()
            self.maintenance.start()
        except Exception:
            self._stop_sampling()
            self.maintenance.stop()
            self.worker.stop()
            self.writer.stop()
            raise

        return {
            "orphans": recovery,
            "interrupted": interrupted,
        }

    def _stop_sampling(self):
        stop = getattr(
            self.coordinator,
            "stop_clip_sampling",
            None,
        )

        if stop is not None:
            stop()

    def stop(self, drain=True, *, producers_stopped=True):
        def attempt(name, action):
            try:
                return bool(action())
            except Exception:
                logger.exception(
                    "clip_pipeline_shutdown_failed component=%s",
                    name,
                )
                return False

        def stop_sampling():
            self._stop_sampling()
            return True

        sampling_ok = attempt(
            "sampling", stop_sampling
        )

        maintenance_ok = attempt(
            "maintenance", self.maintenance.stop
        )

        writer_ok = attempt(
            "writer",
            lambda: self.writer.stop(timeout=30),
        )

        drain_ok = not drain

        def reconcile_and_drain():
            recovery = self.lifecycle.reconcile_orphans(
                self.inbox.get_job_state,
                lambda event_id:
                    self.repository.get_event(
                        event_id
                    ) is not None,
            )

            if recovery["errors"]:
                return False

            self.lifecycle.recover_interrupted()

            return self.worker.drain(timeout=180)

        if (
            drain
            and producers_stopped
            and sampling_ok
            and maintenance_ok
            and writer_ok
        ):
            drain_ok = attempt(
                "drain", reconcile_and_drain
            )

        worker_ok = attempt(
            "worker",
            lambda: self.worker.stop(timeout=30),
        )

        components_ok = (
            sampling_ok
            and maintenance_ok
            and writer_ok
            and worker_ok
        )

        keeper_ok = False

        def close_keeper():
            self.spool.stop_wal_keeper()
            return True

        if producers_stopped and components_ok:
            keeper_ok = attempt(
                "wal_keeper", close_keeper
            )

        return (
            components_ok
            and drain_ok
            and keeper_ok
        )

    def is_alive(self):
        return self.worker.is_alive()

    def get_pending_count(self):
        return self.telemetry.read(
            "pending",
            self.worker.get_pending_count,
            default=-1,
        )

    def stats(self):
        sampling = getattr(
            self.coordinator,
            "clip_sampling_stats",
            lambda: {},
        )

        result = {
            "sampling": sampling(),
            "writer": self.writer.stats(),
            "worker": self.telemetry.read(
                "worker",
                self.worker.stats,
                default={},
            ),
            "storage": self.telemetry.read(
                "storage",
                self.maintenance.stats,
                default={},
            ),
        }

        result["telemetry"] = self.telemetry.status()

        return result
