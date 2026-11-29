from io import BytesIO
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from openpyxl import load_workbook

from app import administration
from app.hotel.store import HotelStore
from app.hotel.models import HotelVehicleEvent
from app import config
from test_canonical_visits import sample
from test_manual_administration import client, login


BASE = "/api/hotel/visit-cases"


def payload(**changes):
    return {
        "plate": "ABC1234",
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
    prepare_context("entry", "exit")
    response = client.patch(BASE + "/entry/edit", json=payload())
    association = response.json()["result"]["association"]
    assert association["exit_event_id"] == "exit"
    assert association["origin"] == "manual_correction_auto"
    assert client.get(BASE + "/indicators").json()["visits_completed"] == 1


def test_corrected_exit_reconciles_unique_entry(client):
    login(client)
    prepare_context("entry2", "unknown")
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
    prepare_context("entry")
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
                room_number=3,
                room_confidence=0.9,
                room_status="CONFIRMADA",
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
    store.close()
    upgraded = HotelStore(str(path))
    try:
        assert tuple(upgraded.conn.execute("SELECT * FROM hotel_vehicle_events").fetchone()) == original
        assert upgraded.conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='event_record_corrections'"
        ).fetchone()
        assert upgraded.conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        upgraded.close()
