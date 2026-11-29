import os
from pathlib import Path

from playwright.sync_api import expect

from test_dashboard_regression import browser_login, browser_page, runtime_fixture
from test_manual_administration import client


def test_phase_g_editor_desktop_and_mobile(browser_page, tmp_path):
    page, base = browser_page
    browser_login(page, base)
    output = Path(os.environ.get("HOTEL_SCREENSHOT_DIR", tmp_path))
    output.mkdir(parents=True, exist_ok=True)
    page.set_viewport_size({"width": 1440, "height": 960})
    expect(page.locator(".cards button")).to_have_count(4)
    expect(page.locator("#eventsTable tr")).to_have_count(6)
    expect(page.locator("#statEntradas")).not_to_have_text("—")
    expect(page.locator("#detectorStatus")).to_contain_text("Detector")
    page.screenshot(path=output / "fase-g-dashboard-escritorio.png", full_page=True)
    row = page.locator("#eventsTable tr").filter(has=page.locator('[data-detail="entry"]'))
    row.get_by_role("button", name="Editar", exact=True).click()
    editor = page.locator("#editor")
    expect(editor).to_be_visible()
    expect(editor.get_by_label("Placa corregida")).to_have_value("ABC1234")
    expect(editor.get_by_label("Confirmar placa ingresada; vacío significa dejar explícitamente sin placa")).not_to_be_checked()
    expect(editor.get_by_label("Clasificación")).to_have_value("entry")
    expect(editor.get_by_label("Motivo de la corrección")).to_be_visible()
    page.screenshot(path=output / "fase-g-editor-escritorio.png", full_page=True)
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.screenshot(path=output / "fase-g-editor-movil.png", full_page=True)
    editor.get_by_label("Placa corregida").fill("WEB4400")
    expect(editor.get_by_label("Confirmar placa ingresada; vacío significa dejar explícitamente sin placa")).to_be_checked()
    editor.get_by_label("Habitación").select_option("2")
    editor.get_by_label("Motivo de la corrección").fill("Verificación local del editor integral")
    editor.get_by_role("button", name="Guardar cambios").click()
    expect(page.locator("#operationMessage")).to_contain_text("Corrección guardada")
    page.reload()
    expect(page.locator("#eventsTable")).to_contain_text("WEB4400")
