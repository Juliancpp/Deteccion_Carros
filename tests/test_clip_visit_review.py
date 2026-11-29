import pytest

from app.hotel.store import HotelStore
from app.hotel import visits
from app.media.clip_repository import ClipRepository


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "hotel.db"
    store = HotelStore(str(path))

    with store.conn:
        for event_id, kind, movement, event_type, instant in [
            ("entry", "entry", "INWARD", "ENTRADA_NORMAL", 100),
            ("exit", "exit", "OUTWARD", "SALIDA_NORMAL", 200),
            ("other", "entry", "INWARD", "ENTRADA_NORMAL", 300),
        ]:
            store.conn.execute("""
                INSERT INTO hotel_vehicle_events (
                    event_id, occurred_at,
                    camera_id, camera_name,
                    track_id, movement, event_type,
                    plate_confidence, plate_status,
                    plate_candidates,
                    room_confidence, room_status,
                    vehicle_class, vehicle_confidence,
                    review_required, notes, clip_status
                ) VALUES (
                    ?, '2026-11-27T12:00:00+00:00',
                    'A1', 'Entrada',
                    10, ?, ?,
                    0, 'NO_LEGIBLE', '[]',
                    0, 'NO_DET',
                    'car', 0.9,
                    0, '', 'PENDING'
                )
            """, (
                event_id, movement, event_type,
            ))

            store.conn.execute("""
                INSERT INTO visit_cases (
                    id, kind, instant, review
                ) VALUES (?, ?, ?, 0)
            """, (
                event_id, kind, instant,
            ))

        visits.link(
            store.conn,
            "entry", "exit",
            "manual", "1",
        )

    store.close()

    return ClipRepository(path)


def fail_clip(repo, event_id):
    return repo.commit_result(
        event_id=event_id,
        status="FAILED",
        reason="NO_FRAMES",
        path=None,
        coverage={"coverage_ratio": 0},
        video=None,
    )


def pending(repo, event_id):
    with repo.connection() as conn:
        return conn.execute("""
            SELECT pending
            FROM current_visits
            WHERE id=?
        """, (event_id,)).fetchone()[0]


def test_entry_failure_requires_review(repo):
    fail_clip(repo, "entry")

    assert pending(repo, "entry") == 1


def test_exit_failure_requires_visit_review(repo):
    fail_clip(repo, "exit")

    assert pending(repo, "entry") == 1


def test_unrelated_visit_not_modified(repo):
    fail_clip(repo, "exit")

    assert pending(repo, "other") == 0


def test_association_preserved(repo):
    fail_clip(repo, "exit")

    with repo.connection() as conn:
        row = conn.execute("""
            SELECT exit_event_id
            FROM current_visits
            WHERE id='entry'
        """).fetchone()

        assert row["exit_event_id"] == "exit"


def test_history_uses_canonical_owner(repo):
    fail_clip(repo, "exit")

    with repo.connection() as conn:
        row = conn.execute("""
            SELECT visit_id
            FROM visit_history
            WHERE action='EVIDENCIA_VIDEO_INCOMPLETA'
        """).fetchone()

        assert row["visit_id"] == "entry"


def test_retry_does_not_duplicate_history(repo):
    assert fail_clip(repo, "exit")
    assert not fail_clip(repo, "exit")

    with repo.connection() as conn:
        count = conn.execute("""
            SELECT count(*)
            FROM visit_history
            WHERE action='EVIDENCIA_VIDEO_INCOMPLETA'
        """).fetchone()[0]

    assert count == 1


def test_partial_video_requires_review(repo, tmp_path):
    path = tmp_path / "partial.mp4"
    path.write_bytes(b"test evidence")

    repo.commit_result(
        event_id="exit",
        status="PARTIAL",
        reason="INCOMPLETE_COVERAGE",
        path=str(path),
        coverage={"coverage_ratio": 0.5},
        video={"frame_count": 55},
    )

    assert pending(repo, "entry") == 1


def test_ready_video_does_not_create_review(repo, tmp_path):
    path = tmp_path / "ready.mp4"
    path.write_bytes(b"test evidence")

    repo.commit_result(
        event_id="exit",
        status="READY",
        reason="COMPLETE",
        path=str(path),
        coverage={"coverage_ratio": 1},
        video={"frame_count": 55},
    )

    assert pending(repo, "entry") == 0


def test_history_failure_rolls_back_everything(repo):
    import sqlite3

    with repo.connection() as conn:
        conn.execute("""
            CREATE TRIGGER reject_video_history
            BEFORE INSERT ON visit_history
            WHEN NEW.action='EVIDENCIA_VIDEO_INCOMPLETA'
            BEGIN
                SELECT RAISE(ABORT, 'history failure');
            END
        """)

    with pytest.raises(sqlite3.IntegrityError):
        fail_clip(repo, "exit")

    assert pending(repo, "entry") == 0
    assert repo.get_result("exit") is None
    assert repo.get_event("exit")["clip_status"] == "PENDING"
