import pytest

from app.hotel.store import HotelStore
from app.media.clip_repository import ClipRepository


@pytest.fixture
def repository(tmp_path):
    path = tmp_path / "hotel.db"

    store = HotelStore(str(path))

    with store.conn:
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
                'e1', '2026-11-27T12:00:00+00:00',
                'A1', 'Entrada',
                10, 'INWARD', 'ENTRADA_NORMAL',
                0.0, 'NO_LEGIBLE', '[]',
                0.0, 'NO_DET',
                'car', 0.9,
                0, '', 'PENDING'
            )
        """)

    store.close()

    return ClipRepository(path)


def payload(tmp_path, status="READY"):
    path = tmp_path / "clip.mp4"
    path.write_bytes(b"test repository evidence")

    return {
        "event_id": "e1",
        "status": status,
        "reason": "COMPLETE",
        "path": str(path),
        "coverage": {
            "coverage_ratio": 1.0,
        },
        "video": {
            "frame_count": 55,
        },
    }


def test_ready_commit(repository, tmp_path):
    data = payload(tmp_path)

    assert repository.commit_result(**data)

    event = repository.get_event("e1")
    result = repository.get_result("e1")

    assert event["clip_status"] == "READY"
    assert event["clip_path"] == data["path"]
    assert result["coverage"]["coverage_ratio"] == 1
    assert len(result["sha256"]) == 64


def test_partial_requires_review(repository, tmp_path):
    data = payload(tmp_path, "PARTIAL")
    data["reason"] = "INCOMPLETE_COVERAGE"

    repository.commit_result(**data)

    event = repository.get_event("e1")

    assert event["clip_status"] == "PARTIAL"
    assert event["review_required"] == 1
    assert event["clip_error"] == data["reason"]


def test_failed_requires_review(repository):
    repository.commit_result(
        event_id="e1",
        status="FAILED",
        reason="NO_FRAMES",
        path=None,
        coverage={"coverage_ratio": 0},
        video=None,
    )

    event = repository.get_event("e1")

    assert event["clip_status"] == "FAILED"
    assert event["review_required"] == 1
    assert event["clip_path"] is None


def test_idempotent_commit(repository, tmp_path):
    data = payload(tmp_path)

    assert repository.commit_result(**data)
    assert not repository.commit_result(**data)

    with repository.connection() as conn:
        count = conn.execute("""
            SELECT count(*)
            FROM hotel_event_audit
            WHERE event_id='e1'
              AND field_name='clip_status'
        """).fetchone()[0]

    assert count == 1


def test_conflicting_result_rejected(
    repository, tmp_path
):
    data = payload(tmp_path)

    repository.commit_result(**data)

    data["status"] = "PARTIAL"

    with pytest.raises(ValueError):
        repository.commit_result(**data)


def test_missing_file_rejected(repository, tmp_path):
    data = payload(tmp_path)
    data["path"] = str(tmp_path / "missing.mp4")

    with pytest.raises(FileNotFoundError):
        repository.commit_result(**data)

    assert repository.get_result("e1") is None


def test_missing_event_rejected(repository, tmp_path):
    data = payload(tmp_path)
    data["event_id"] = "missing"

    with pytest.raises(LookupError):
        repository.commit_result(**data)


def test_existing_review_preserved(
    repository, tmp_path
):
    with repository.connection() as conn:
        conn.execute("""
            UPDATE hotel_vehicle_events
            SET review_required=1
            WHERE event_id='e1'
        """)

    repository.commit_result(
        **payload(tmp_path)
    )

    assert repository.get_event(
        "e1"
    )["review_required"] == 1


def test_transaction_rollback(repository, tmp_path):
    with repository.connection() as conn:
        conn.execute("""
            CREATE TRIGGER reject_clip_audit
            BEFORE INSERT ON hotel_event_audit
            BEGIN
                SELECT RAISE(ABORT, 'audit failure');
            END
        """)

    import sqlite3

    with pytest.raises(sqlite3.IntegrityError):
        repository.commit_result(
            **payload(tmp_path)
        )

    assert repository.get_result("e1") is None

    assert repository.get_event(
        "e1"
    )["clip_status"] == "PENDING"


def test_reopen_repository(repository, tmp_path):
    repository.commit_result(
        **payload(tmp_path)
    )

    reopened = ClipRepository(repository.db_path)

    assert reopened.get_result(
        "e1"
    )["status"] == "READY"


def test_non_pending_event_protected(
    repository, tmp_path
):
    with repository.connection() as conn:
        conn.execute("""
            UPDATE hotel_vehicle_events
            SET clip_status='READY'
            WHERE event_id='e1'
        """)

    with pytest.raises(ValueError):
        repository.commit_result(
            **payload(tmp_path)
        )

    assert repository.get_result("e1") is None
