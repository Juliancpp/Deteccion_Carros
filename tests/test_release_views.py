"""Replay labeled persistent events and verify all four administrative consumers."""

from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
from pathlib import Path

import cv2
import numpy as np
from openpyxl import load_workbook
from playwright.sync_api import expect
import pytest

from app import config
from app.hotel import visits
from app.hotel.store import HotelStore
from test_canonical_visits import sample
from test_dashboard_regression import browser_page, browser_login, runtime_fixture
from test_manual_administration import client, login


SCENARIOS = json.loads(
    (Path(__file__).parent / "fixtures/release-visits.json").read_text()
)
BASE = "/api/hotel/visit-cases"
MONTH = "2026-08"


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_labeled_visit_views(scenario, browser_page, client, tmp_path, monkeypatch):
    case = SCENARIOS[scenario]
    login(client)
    root = tmp_path / "captures"
    root.mkdir()
    monkeypatch.setattr(config, "CAPTURE_DIR", str(root))
    photo = root / "image.jpg"
    assert cv2.imwrite(str(photo), np.ones((30, 40, 3), np.uint8))
    store = HotelStore(config.HOTEL_DATABASE_PATH)
    try:
        for key, offset, fields in case["events"]:
            store.save_event_and_update_visit(
                sample(
                    key,
                    occurred_at=datetime(2026, 8, 10, 14, tzinfo=timezone.utc)
                    + timedelta(seconds=offset),
                    evidence_path=str(photo),
                    **fields,
                )
            )
            if case.get("restart_after") == key:
                store.close()
                store = HotelStore(config.HOTEL_DATABASE_PATH)
        if "room_correction" in case:
            assert (
                client.patch(
                    BASE + "/in/room", json={"room_number": case["room_correction"]}
                ).status_code
                == 200
            )
        if "plate_correction" in case:
            assert (
                client.patch(
                    BASE + "/in/plate", json={"plate": case["plate_correction"]}
                ).status_code
                == 200
            )
        expected = {
            "visits_completed": set(case["links"]),
            "entries_unpaired": set(case["open"]),
            "exits_unpaired": set(case["orphan"]),
        }
        db_counts = visits.indicators(store.conn, MONTH)
        assert (
            db_counts
            == client.get(BASE + "/indicators", params={"month": MONTH}).json()
        )
        for cat, count in db_counts.items():
            params = dict(category=cat, month=MONTH)
            rows = client.get(BASE, params=params).json()["visits"]
            ids = [r["id"] for r in rows]
            assert len(ids) == len(set(ids)) == count
            if cat in expected:
                assert set(ids) == expected[cat]
            report = client.post("/api/hotel/reports/visits", json=params)
            assert report.status_code == 200
            wb = load_workbook(BytesIO(report.content), read_only=True)
            try:
                assert [r[0] for r in list(wb.active.values)[1:]] == ids
            finally:
                wb.close()
        for entry, exit_key in case["links"].items():
            detail = client.get(BASE + "/" + entry).json()
            assert (
                detail["exit_event_id"] == exit_key and detail["state"] == "COMPLETADA"
            )
            assert all(
                client.get(e["evidence_url"]).status_code == 200
                for e in detail["events"]
            )
        if case.get("plate_correction") or case.get("room_correction"):
            detail = client.get(BASE + "/in").json()
            if "plate_correction" in case:
                assert detail["plate_manual"] == case["plate_correction"]
            if "room_correction" in case:
                assert detail["room_number"] == case["room_correction"]
        page, base = browser_page
        browser_login(page, base)
        page.locator("#monthPicker").fill(MONTH)
        page.locator("#monthPicker").blur()
        for cat, count in db_counts.items():
            expect(page.locator(f'[data-category="{cat}"] strong')).to_have_text(
                str(count)
            )
        assert not store.conn.execute("pragma foreign_key_check").fetchall()
    finally:
        store.close()
