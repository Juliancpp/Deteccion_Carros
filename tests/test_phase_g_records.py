from io import BytesIO
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import sqlite3
from threading import Barrier
import pytest

from openpyxl import load_workbook

from app import administration
from app.hotel.store import HotelStore
from app.hotel import visits
from app.hotel.models import HotelVehicleEvent
from app import config
from test_canonical_visits import sample
from test_manual_administration import client, login


BASE = "/api/hotel/visit-cases"


def payload(**changes):
    return {
        "plate": "ABC1234",
        "plate_confirmed": True,
        "movement_class": "entry",
        "room_number": 3,
        "reason": "Verificación presencial en recepción",
        **changes,
    }


def prepare_context(*event_ids, room=3):
    evidence = str(Path(__file__).parent / "fixtures/visit-synthetic.mp4")
    with administration.connection() as c, c:
        marks = ",".join("?" for _ in event_ids)
        c.execute(
            f"UPDATE hotel_vehicle_events SET evidence_path=?,room_number=?,room_status='CONFIRMADA' "
            f"WHERE event_id IN ({marks})",
            (evidence, room, *event_ids),
        )


def detected_exit(key, plate, occurred_at="2026-09-01T13:30:00"):
    return HotelVehicleEvent(
        event_id=key,
        occurred_at=datetime.fromisoformat(occurred_at),
        camera_id="A5",
        camera_name="Test",
        track_id=8,
        movement="OUTWARD",
        movement_confidence=0.9,
        event_type="SALIDA_NORMAL",
        plate=plate,
        plate_confidence=0.92,
        plate_status="LEIDA",
        plate_candidates=[],
        room_number=None,
        room_confidence=0,
        room_status="NO_DETERMINADA",
        vehicle_class="car",
        vehicle_confidence=0.9,
        evidence_path=None,
        review_required=False,
        notes="",
    )


def test_integral_edit_audits_originals_and_room_assignment(client):
    login(client)
    response = client.patch(BASE + "/entry/edit", json=payload(plate="xyz-0123", room_number=5))
    assert response.status_code == 200
    result = response.json()["result"]
    assert result["previous"]["plate"] == "ABC1234"
    assert result["current"] == {"plate": "XYZ0123", "movement_class": "entry", "room_number": 5}
    detail = client.get(BASE + "/entry").json()
    assert detail["plate"] == "XYZ0123" and detail["room_number"] == 5
    assert detail["events"][0]["movement_original"] == "INWARD"
    assert detail["events"][0]["notes"] == ""
    history = next(x for x in detail["history"] if x["action"] == "REGISTRO_CORREGIDO")
    assert "Verificación presencial" in history["detail"]
    with administration.connection() as c:
        audit = c.execute("SELECT * FROM audit_log WHERE action='RECORD_CHANGED'").fetchone()
        correction = c.execute("SELECT * FROM event_record_corrections WHERE event_id='entry'").fetchone()
        detector = c.execute(
            "SELECT plate,movement,room_number FROM hotel_vehicle_events WHERE event_id='entry'"
        ).fetchone()
    assert audit["user_id"] == 1 and "XYZ0123" in audit["new_value"]
    assert correction["reason"].startswith("Verificación") and correction["corrected_by_user_id"] == 1
    assert tuple(detector) == ("ABC1234", "INWARD", None)


def test_change_entry_to_exit_requires_confirm_if_linked(client):
    login(client)
    linked = client.post(
        "/api/hotel/visits/associate",
        json={"entry_event_id": "entry", "exit_event_id": "exit"},
    ).json()["visit"]
    change = payload(movement_class="exit", room_number=None)
    conflict = client.patch(BASE + "/entry/edit", json=change)
    assert conflict.status_code == 409
    assert conflict.json()["detail"]["impact"]["association_id"] == linked["id"]
    assert client.get(BASE + "/entry").json()["kind"] == "entry"
    accepted = client.patch(BASE + "/entry/edit", json={**change, "confirm_impact": True})
    assert accepted.status_code == 200
    assert accepted.json()["result"]["invalidated_association"]["association_id"] == linked["id"]
    with administration.connection() as c:
        assert c.execute("SELECT kind FROM visit_cases WHERE id='entry'").fetchone()[0] == "exit"
        assert c.execute("SELECT revoked_at FROM visit_links WHERE id=?", (linked["id"],)).fetchone()[0]


def test_change_exit_to_entry_preserves_detector_observation(client):
    login(client)
    response = client.patch(
        BASE + "/similar/edit",
        json=payload(plate="NEW4500", movement_class="entry", room_number=None),
    )
    assert response.status_code == 200
    detail = client.get(BASE + "/similar").json()
    assert detail["kind"] == "entry"
    assert detail["events"][0]["movement_original"] == "OUTWARD"
    assert detail["events"][0]["movement_class"] == "entry"


def test_record_without_plate_can_be_classified_and_assigned(client):
    login(client)
    response = client.patch(
        BASE + "/entry2/edit",
        json=payload(plate="", movement_class="entry", room_number=2),
    )
    assert response.status_code == 200
    detail = client.get(BASE + "/entry2").json()
    assert detail["plate"] is None and detail["room_number"] == 2
    assert detail["events"][0]["plate_manual"] is None


def test_corrected_entry_reconciles_unique_exit(client):
    login(client)
    response = client.patch(BASE + "/entry/edit", json=payload())
    association = response.json()["result"]["association"]
    assert association["exit_event_id"] == "exit"
    assert association["origin"] == "manual_correction_auto"
    assert client.get(BASE + "/indicators").json()["visits_completed"] == 1


def test_edit_requires_bidirectional_human_uniqueness(client):
    login(client)
    result = client.patch(
        BASE + "/entry2/edit",
        json=payload(plate="ABC1234", room_number=None),
    ).json()["result"]
    assert result["association"] is None
    assert [candidate["event_id"] for candidate in result["candidates"]] == ["exit"]
    with administration.connection() as c:
        assert c.execute("SELECT count(*) FROM visit_links WHERE revoked_at IS NULL").fetchone()[0] == 0
        assert c.execute("SELECT review FROM visit_cases WHERE id='entry2'").fetchone()[0] == 1


def test_corrected_exit_reconciles_with_existing_reliable_entry(client):
    login(client)
    # Aislar la pareja inequívoca: el fixture compartido también contiene la salida
    # posterior ``exit`` con ABC1234. Esa segunda salida pertenece al escenario
    # ambiguo cubierto por test_ambiguous_same_plate_stays_pending_until_confirmed.
    with administration.connection() as c, c:
        c.execute(
            "UPDATE hotel_vehicle_events SET plate='ZZZ9999',plate_status='LEIDA',plate_confidence=.9 "
            "WHERE event_id='exit'"
        )
    response = client.patch(
        BASE + "/similar/edit",
        json=payload(plate="ABC1234", movement_class="exit", room_number=None),
    )
    association = response.json()["result"]["association"]
    assert association["entry_event_id"] == "entry"
    assert association["exit_event_id"] == "similar"
    assert not association["same_room"] and not association["same_track"]
    assert not association["evidence_available"]


def test_both_manually_corrected_plates_reconcile(client):
    login(client)
    first = client.patch(
        BASE + "/entry2/edit",
        json=payload(plate="QWE9876", room_number=3),
    )
    assert first.status_code == 200 and first.json()["result"]["association"] is None
    second = client.patch(
        BASE + "/unknown/edit",
        json=payload(plate="QWE9876", movement_class="exit", room_number=None),
    )
    association = second.json()["result"]["association"]
    assert association["entry_event_id"] == "entry2" and association["exit_event_id"] == "unknown"


def test_later_detector_event_uses_human_correction(client):
    login(client)
    corrected = client.patch(BASE + "/entry/edit", json=payload(plate="LATE123", room_number=3))
    assert corrected.status_code == 200
    evidence = str(Path(__file__).parent / "fixtures/visit-synthetic.mp4")
    store = HotelStore(config.HOTEL_DATABASE_PATH)
    try:
        store.save_event_and_update_visit(
            HotelVehicleEvent(
                event_id="later-exit",
                occurred_at=datetime.fromisoformat("2026-09-01T13:30:00"),
                camera_id="A5",
                camera_name="Test",
                track_id=8,
                movement="OUTWARD",
                movement_confidence=0.9,
                event_type="SALIDA_NORMAL",
                plate="LATE123",
                plate_confidence=0.92,
                plate_status="LEIDA",
                plate_candidates=[],
                room_number=None,
                room_confidence=0,
                room_status="NO_DETERMINADA",
                vehicle_class="car",
                vehicle_confidence=0.9,
                evidence_path=evidence,
                review_required=False,
                notes="",
            )
        )
        assert store.conn.execute(
            "SELECT exit_event_id FROM current_visits WHERE id='entry'"
        ).fetchone()[0] == "later-exit"
    finally:
        store.close()


def test_ingest_requires_bidirectional_human_uniqueness(client):
    login(client)
    assert client.patch(
        BASE + "/entry/edit",
        json=payload(plate="BID7777", room_number=None),
    ).status_code == 200
    with administration.connection() as c, c:
        c.execute(
            "UPDATE hotel_vehicle_events SET plate='BID7777',plate_status='LEIDA',plate_confidence=.9 "
            "WHERE event_id='exit'"
        )
    store = HotelStore(config.HOTEL_DATABASE_PATH)
    try:
        store.save_event_and_update_visit(detected_exit("bidirectional-exit", "BID7777"))
        assert store.conn.execute(
            "SELECT count(*) FROM visit_links WHERE revoked_at IS NULL"
        ).fetchone()[0] == 0
        pending = store.conn.execute(
            "SELECT pending FROM current_visits WHERE id='bidirectional-exit'"
        ).fetchone()[0]
        assert pending == 1
    finally:
        store.close()


def test_detector_actor_is_not_converted_to_user_id(client):
    login(client)
    assert client.patch(
        BASE + "/entry/edit",
        json=payload(plate="ACT7000", room_number=None),
    ).status_code == 200
    store = HotelStore(config.HOTEL_DATABASE_PATH)
    try:
        store.save_event_and_update_visit(detected_exit("actor-exit", "ACT7000"))
        row = store.conn.execute(
            """SELECT linked_by_user_id,association_origin,record_corrected_by_user_id
            FROM current_visits WHERE id='entry'"""
        ).fetchone()
        assert row["linked_by_user_id"] is None
        assert row["association_origin"] == "manual_correction_auto"
        assert row["record_corrected_by_user_id"] == 1
        actor = store.conn.execute(
            "SELECT actor FROM visit_links WHERE revoked_at IS NULL"
        ).fetchone()[0]
        assert actor == "detector_after_manual_correction"
    finally:
        store.close()


def test_ambiguous_same_plate_stays_pending_until_confirmed(client):
    login(client)
    prepare_context("entry", "exit", "similar")
    with administration.connection() as c, c:
        c.execute("UPDATE hotel_vehicle_events SET plate='ABC1234' WHERE event_id='similar'")
    response = client.patch(BASE + "/entry/edit", json=payload())
    result = response.json()["result"]
    assert result["association"] is None
    assert {x["event_id"] for x in result["candidates"]} == {"exit", "similar"}
    chosen = client.patch(BASE + "/entry/edit", json=payload(association_event_id="similar"))
    assert chosen.json()["result"]["association"]["origin"] == "manual_correction"
    with administration.connection() as c:
        assert c.execute("SELECT count(*) FROM visit_links WHERE revoked_at IS NULL").fetchone()[0] == 1


def test_multiple_entries_for_one_corrected_exit_stay_pending(client):
    login(client)
    for event_id in ("entry", "entry2"):
        response = client.patch(
            BASE + f"/{event_id}/edit",
            json=payload(plate="MUL1000", room_number=None),
        )
        assert response.status_code == 200
    result = client.patch(
        BASE + "/exit/edit",
        json=payload(plate="MUL1000", movement_class="exit", room_number=None),
    ).json()["result"]
    assert result["association"] is None
    assert {x["event_id"] for x in result["candidates"]} == {"entry", "entry2"}


def test_conflicting_rooms_block_human_plate_reconciliation(client):
    login(client)
    assert client.patch(
        BASE + "/entry/edit", json=payload(plate="ROOM100", room_number=3)
    ).status_code == 200
    with administration.connection() as c, c:
        c.execute(
            "UPDATE hotel_vehicle_events SET room_number=4,room_status='CONFIRMADA' WHERE event_id='exit'"
        )
    result = client.patch(
        BASE + "/exit/edit",
        json=payload(plate="ROOM100", movement_class="exit", room_number=None),
    ).json()["result"]
    assert result["association"] is None and result["candidates"] == []


def test_partial_ocr_is_not_a_human_plate_match_without_confirmation(client):
    login(client)
    with administration.connection() as c, c:
        c.execute(
            "UPDATE hotel_vehicle_events SET plate='PAR123',plate_status='PARCIAL' WHERE event_id='entry'"
        )
        c.execute("UPDATE hotel_vehicle_events SET plate='PAR123' WHERE event_id='exit'")
    result = client.patch(
        BASE + "/entry/edit",
        json=payload(plate="PAR123", plate_confirmed=False, room_number=2),
    ).json()["result"]
    assert result["association"] is None and result["candidates"] == []


def test_invalid_chronology_never_reconciles(client):
    login(client)
    assert client.patch(
        BASE + "/entry/edit", json=payload(plate="TIME100", room_number=None)
    ).status_code == 200
    result = client.patch(
        BASE + "/early/edit",
        json=payload(plate="TIME100", movement_class="exit", room_number=None),
    ).json()["result"]
    assert result["association"] is None


def test_exceptionally_closed_entry_is_not_a_candidate(client):
    login(client)
    with administration.connection() as c, c:
        visits.exceptional(c, "entry", 1, "Cierre verificado previamente")
    result = client.patch(
        BASE + "/exit/edit",
        json=payload(plate="ABC1234", movement_class="exit", room_number=None),
    ).json()["result"]
    assert result["association"] is None
    with administration.connection() as c:
        assert c.execute("SELECT count(*) FROM visit_links WHERE revoked_at IS NULL").fetchone()[0] == 0


def test_movement_away_from_entry_clears_operational_room_and_can_restore(client):
    login(client)
    initial = payload(plate="", plate_confirmed=False, room_number=4)
    assert client.patch(BASE + "/entry/edit", json=initial).status_code == 200
    changed = client.patch(
        BASE + "/entry/edit",
        json=payload(plate="", plate_confirmed=False, movement_class="exit", room_number=None),
    )
    assert changed.status_code == 200
    detail = client.get(BASE + "/entry").json()
    assert detail["kind"] == "exit" and detail["room_number"] is None
    listing = client.get(BASE, params={"q": "entry"}).json()["visits"]
    assert next(x for x in listing if x["id"] == "entry")["room_number"] is None
    report = client.post("/api/hotel/reports/visits", json={"q": "entry"})
    rows = list(load_workbook(BytesIO(report.content), read_only=True).active.values)
    exported = next(row for row in rows[1:] if row[0] == "entry")
    assert exported[1] == "SALIDA_HUERFANA" and exported[5] is None
    indicators = client.get(BASE + "/indicators").json()
    for category, count in indicators.items():
        assert client.get(BASE, params={"category": category}).json()["total"] == count
    with administration.connection() as c:
        rooms = c.execute("SELECT number FROM visit_rooms WHERE visit_id='entry' ORDER BY id").fetchall()
    assert [row[0] for row in rooms][-2:] == [4, None]
    restored = client.patch(
        BASE + "/entry/edit",
        json=payload(plate="", plate_confirmed=False, movement_class="entry", room_number=2),
    )
    assert restored.status_code == 200
    assert client.get(BASE + "/entry").json()["room_number"] == 2


def test_operator_can_explicitly_remove_wrong_plate(client):
    login(client)
    response = client.patch(
        BASE + "/entry/edit",
        json=payload(plate="", plate_confirmed=True, room_number=None),
    )
    assert response.status_code == 200
    detail = client.get(BASE + "/entry").json()
    assert detail["plate"] is None
    assert detail["plate_original"] == "ABC1234"
    assert detail["events"][0]["plate_removed"] == 1
    listing = client.get(BASE, params={"q": "entry"}).json()["visits"]
    assert next(x for x in listing if x["id"] == "entry")["plate"] is None
    with administration.connection() as c:
        removal = c.execute("SELECT * FROM event_plate_removals WHERE event_id='entry'").fetchone()
        original = c.execute("SELECT plate FROM hotel_vehicle_events WHERE event_id='entry'").fetchone()[0]
    assert removal["reason"].startswith("Verificación") and original == "ABC1234"


def test_invalid_time_room_permissions_csrf_and_retry(client):
    assert client.patch(BASE + "/entry/edit", json=payload()).status_code == 401
    login(client)
    assert client.patch(BASE + "/entry/edit", json=payload(reason="")).status_code == 422
    assert client.patch(BASE + "/entry/edit", json=payload(room_number=99)).status_code == 422
    csrf = client.headers.pop("X-CSRF-Token")
    assert client.patch(BASE + "/entry/edit", json=payload()).status_code == 403
    client.headers["X-CSRF-Token"] = csrf
    key = {"Idempotency-Key": "phase-g-repeat"}
    first = client.patch(BASE + "/entry/edit", json=payload(plate="IDM0001"), headers=key)
    second = client.patch(BASE + "/entry/edit", json=payload(plate="IDM0001"), headers=key)
    assert first.json() == second.json()
    with administration.connection() as c:
        assert c.execute("SELECT count(*) FROM audit_log WHERE action='RECORD_CHANGED'").fetchone()[0] == 1
    early = client.patch(
        BASE + "/early/edit",
        json=payload(movement_class="exit", room_number=None, plate="IDM0001"),
    ).json()["result"]
    assert early["association"] is None


def test_concurrent_reconciliation_keeps_one_active_link(client):
    login(client)
    prepare_context("entry", "exit")
    user = {"id": 1, "username": "operator", "role": "operator"}
    data = payload()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(
            pool.map(
                lambda token: administration.edit_record("entry", data, user, token),
                ("concurrent-a", "concurrent-b"),
            )
        )
    assert any(x["association"] for x in results)
    with administration.connection() as c:
        assert c.execute("SELECT count(*) FROM visit_links WHERE revoked_at IS NULL").fetchone()[0] == 1


def test_historical_source_and_dashboard_excel_consistency(client):
    login(client)
    with administration.connection() as c, c:
        c.execute("UPDATE hotel_vehicle_events SET source='historical_import' WHERE event_id='entry'")
    assert client.patch(BASE + "/entry/edit", json=payload(plate="HIS1001", room_number=None)).status_code == 200
    listing = client.get(BASE, params={"plate": "HIS1001"}).json()
    assert listing["total"] == 1 and listing["visits"][0]["source"] == "historical_import"
    indicators = client.get(BASE + "/indicators").json()
    assert client.get(BASE, params={"category": "entries_unpaired"}).json()["total"] == indicators["entries_unpaired"]
    report = client.post("/api/hotel/reports/visits", json={"plate": "HIS1001"})
    rows = list(load_workbook(BytesIO(report.content), read_only=True).active.values)
    assert report.headers["X-Visit-Count"] == "1" and rows[1][6] == "HIS1001"


def test_additive_schema_upgrade_preserves_existing_events(tmp_path):
    path = tmp_path / "pre-g.db"
    store = HotelStore(str(path))
    store.save_event_and_update_visit(sample("preserved"))
    original = tuple(store.conn.execute("SELECT * FROM hotel_vehicle_events").fetchone())
    with store.conn:
        store.conn.execute("DROP VIEW current_visits")
        store.conn.execute("DROP TABLE event_record_corrections")
        store.conn.execute("DROP TABLE event_plate_removals")
    store.close()
    upgraded = HotelStore(str(path))
    try:
        assert tuple(upgraded.conn.execute("SELECT * FROM hotel_vehicle_events").fetchone()) == original
        assert upgraded.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='event_record_corrections'"
        ).fetchone()
        assert upgraded.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='event_plate_removals'"
        ).fetchone()
        assert upgraded.conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        upgraded.close()

    barrier = Barrier(3)

    def migrate_again():
        barrier.wait()
        reopened = HotelStore(str(path))
        try:
            return reopened.conn.execute("SELECT count(*) FROM current_visits").fetchone()[0]
        finally:
            reopened.close()

    def read_during_migrations():
        barrier.wait()
        with sqlite3.connect(path, timeout=5) as reader:
            return [reader.execute("SELECT count(*) FROM current_visits").fetchone()[0] for _ in range(25)]

    with ThreadPoolExecutor(max_workers=3) as pool:
        migrations = [pool.submit(migrate_again) for _ in range(2)]
        reads = pool.submit(read_during_migrations)
        assert [future.result() for future in migrations] == [1, 1]
        assert reads.result() == [1] * 25
    final = HotelStore(str(path))
    try:
        assert final.conn.execute("SELECT count(*) FROM hotel_vehicle_events").fetchone()[0] == 1
        assert final.conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        final.close()


def test_failed_view_migration_keeps_previous_view_available(tmp_path, monkeypatch):
    path = tmp_path / "rollback.db"
    store = HotelStore(str(path))
    store.save_event_and_update_visit(sample("stable-view"))
    previous_sql = store.conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='view' AND name='current_visits'"
    ).fetchone()[0]
    store.close()
    broken = visits.SCHEMA.replace("COMMIT;", "SELECT * FROM phase_g1_missing_table; COMMIT;")
    monkeypatch.setattr(visits, "SCHEMA", broken)
    with pytest.raises(sqlite3.OperationalError):
        HotelStore(str(path))
    with sqlite3.connect(path) as reader:
        assert reader.execute("SELECT count(*) FROM current_visits").fetchone()[0] == 1
        assert reader.execute(
            "SELECT sql FROM sqlite_master WHERE type='view' AND name='current_visits'"
        ).fetchone()[0] == previous_sql
