"""
Deteccion_Carros — API REST (FastAPI)
======================================
Servidor web para consultar eventos, estadísticas y evidencias del Hotel MVP.
"""

import os
import sys
import hmac
import json
import hashlib
import time
from datetime import datetime
from pathlib import Path
from typing import Annotated, Literal, Optional

from fastapi import Header, Query, FastAPI, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from dotenv import load_dotenv

# Add project root to path
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
load_dotenv(PROJECT_ROOT / '.env', override=False)

import app.config as config
from app.database import DatabaseManager
from app.hotel.store import HotelStore
from app.export.excel_exporter import HotelExcelExporter
from app.runtime import is_valid_jpeg, runtime_snapshot_path, snapshot_info, validate_runtime_camera
from app.hotel import visits as canonical
from app import administration as admin
from app import visit_dashboard as visit_queries
from contextlib import asynccontextmanager
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field


@asynccontextmanager
async def lifespan(app):
    store = HotelStore(config.HOTEL_DATABASE_PATH)
    store.close()
    admin.migrate()
    yield


app = FastAPI(title="Deteccion_Carros Dashboard", version="1.1.0", lifespan=lifespan)
SESSION_COOKIE = "hotel_relax_session"
CSRF_COOKIE = "hotel_relax_csrf"
_login_failures: dict[str, tuple[int, float]] = {}


def _cookie_secure(request: Request | None = None) -> bool:
    if os.getenv("DASHBOARD_ENV", "").lower() == "production":
        return True
    mode = os.getenv("DASHBOARD_COOKIE_SECURE", "auto").lower()
    if mode in {"true", "false"}:
        return mode == "true"
    return bool(request and request.url.scheme == "https")


def _set_session_cookie(response: Response, user_id: int, request: Request | None = None) -> str:
    max_age = max(300, min(int(float(os.getenv("DASHBOARD_SESSION_HOURS", "8")) * 3600), 86400))
    token, csrf = admin.new_session(user_id, max_age)
    response.set_cookie(SESSION_COOKIE, token, max_age=max_age, httponly=True,
                        secure=_cookie_secure(request), samesite="lax", path="/")
    response.set_cookie(CSRF_COOKIE, csrf, max_age=max_age, httponly=False,
                        secure=_cookie_secure(request), samesite="lax", path="/")
    response.headers["Cache-Control"] = "no-store"
    return csrf


def _clear_session_cookie(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE, path="/")
    response.delete_cookie(CSRF_COOKIE, path="/")


def _client_key(request: Request) -> str:
    return request.client.host if request.client else "local"


def check_auth(request: Request) -> dict:
    user = admin.session(request.cookies.get(SESSION_COOKIE))
    if not user:
        raise HTTPException(status_code=401, detail="Sesión requerida.")
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        token = request.headers.get("X-CSRF-Token", "")
        if not hmac.compare_digest(token.encode(), user["csrf_token"].encode()):
            raise HTTPException(status_code=403, detail="CSRF token inválido.")
    return {k: user[k] for k in ("id", "username", "role")}


@app.middleware("http")
async def private_responses(request, call_next):
    if request.url.path == '/static/index.html':
        return RedirectResponse('/', status_code=303)
    response = await call_next(request)
    if request.url.path.startswith(("/api/", "/media/", "/downloads/")) or request.url.path in {"/", "/login"}:
        response.headers["Cache-Control"] = "no-store"
    elif request.url.path.startswith('/static/'):
        response.headers['Cache-Control'] = 'no-cache, max-age=0, must-revalidate'
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    return response


# Initialize DB managers
# Historical mirror is optional for the canonical dashboard. Open it on first use.
from functools import lru_cache


@lru_cache(maxsize=1)
def legacy_database(path):
    return DatabaseManager(db_path=path)


# Static mounts
WEB_DIR = Path(config.BASE_DIR) / "web"
app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")


def web_page(filename: str):
    """Bind each HTML response to the exact asset contents, including through proxies."""
    html = (WEB_DIR / filename).read_text(encoding='utf-8')
    for asset in ('app.js', 'style.css', 'dashboard.css'):
        version = hashlib.sha256((WEB_DIR / asset).read_bytes()).hexdigest()[:16]
        html = html.replace(f'/static/{asset}"', f'/static/{asset}?v={version}"')
    return HTMLResponse(html)


@app.get("/")
def dashboard(request: Request):
    """Sirve el dashboard web."""
    if not admin.session(request.cookies.get(SESSION_COOKIE)):
        return RedirectResponse('/login', status_code=303)
    return web_page('index.html')


@app.get("/login", response_class=HTMLResponse)
def login_page():
    return web_page('login.html')


class LoginPayload(BaseModel):
    username: str = Field(min_length=1, max_length=100)
    password: str = Field(min_length=1, max_length=1024)


@app.post("/api/auth/login")
def login(request: Request, response: Response, payload: LoginPayload):
    key = _client_key(request)
    attempts, locked_until = _login_failures.get(key, (0, 0.0))
    current = time.time()
    if locked_until > current:
        raise HTTPException(429, "Bloqueo temporal activo.")
    if locked_until:
        attempts = 0
    user = admin.authenticate(payload.username.strip(), payload.password)
    if not user:
        attempts += 1
        limit = int(os.getenv("DASHBOARD_LOGIN_MAX_ATTEMPTS", "5"))
        seconds = int(os.getenv("DASHBOARD_LOGIN_LOCK_SECONDS", "300"))
        _login_failures[key] = (attempts, current + seconds if attempts >= limit else 0)
        raise HTTPException(401, "Credenciales incorrectas.")
    _login_failures.pop(key, None)
    admin.revoke(request.cookies.get(SESSION_COOKIE))
    csrf = _set_session_cookie(response, user["id"], request)
    return {"ok": True, "authenticated": True, "username": user["username"], "user": user, "csrf_token": csrf}


@app.post("/api/auth/logout")
def logout(request: Request, response: Response, authenticated: dict = Depends(check_auth)):
    admin.revoke(request.cookies.get(SESSION_COOKIE))
    _clear_session_cookie(response)
    return {"ok": True}


@app.get("/api/auth/me")
def auth_me(request: Request, authenticated: dict = Depends(check_auth)):
    user = admin.session(request.cookies.get(SESSION_COOKIE))
    return {"authenticated": True, "user": authenticated, "username": authenticated["username"], "csrf_token": user["csrf_token"]}


@app.get("/api/health")
def health():
    status_path = Path(config.BASE_DIR) / "data" / "runtime" / "hotel_status.json"
    detector_heartbeat = False
    if status_path.is_file():
        try:
            data = json.loads(status_path.read_text(encoding="utf-8"))
            detector_heartbeat = bool(data.get("running")) and bool(data.get("main_loop_heartbeat") or data.get("updated_at"))
        except Exception:
            detector_heartbeat = False
    database = Path(config.HOTEL_DATABASE_PATH).exists()
    snapshots = {cam: snapshot_info(cam).available for cam in ("A1", "A5")}
    overall = "ok" if detector_heartbeat and database else "degraded"
    return {"status": overall, "dashboard": True, "detector_heartbeat": detector_heartbeat, "database": database, "snapshots": snapshots}


# ─── Legacy endpoints for backwards compatibility ───────────────────
@app.get("/api/events")
def get_events(authenticated: bool = Depends(check_auth)):
    """Devuelve los últimos eventos de la base tradicional."""
    return {"events": _events_with_image_urls(legacy_database(config.DATABASE_PATH).get_events(limit=50))}


@app.get("/api/events/{limit}")
def get_events_limit(limit: int, authenticated: bool = Depends(check_auth)):
    """Devuelve los últimos N eventos de la base tradicional."""
    safe_limit = max(1, min(limit, 500))
    return {"events": _events_with_image_urls(legacy_database(config.DATABASE_PATH).get_events(limit=safe_limit))}


@app.get("/api/stats")
def get_stats(authenticated: bool = Depends(check_auth)):
    """Devuelve métricas del día y distribución por hora."""
    events = legacy_database(config.DATABASE_PATH).get_events(limit=5000)
    today = datetime.now().date()
    today_events = [
        event for event in events if datetime.fromisoformat(event["fecha_hora"]).date() == today
    ]

    entradas = sum(1 for event in today_events if event["tipo_evento"].lower() == "entrada")
    salidas = sum(1 for event in today_events if event["tipo_evento"].lower() == "salida")
    vehicles_by_hour = [{"hour": f"{hour:02d}:00", "count": 0} for hour in range(24)]

    for event in today_events:
        hour = datetime.fromisoformat(event["fecha_hora"]).hour
        vehicles_by_hour[hour]["count"] += 1

    return {
        "entradas_hoy": entradas,
        "salidas_hoy": salidas,
        "total_vehiculos": len(today_events),
        "vehiculos_por_hora": vehicles_by_hour,
    }


def _events_with_image_urls(events: list) -> list:
    return [{**event, "imagen_url": _image_url(event.get("imagen", ""))} for event in events]


def _image_url(image_path: str) -> str:
    if not image_path:
        return ""
    abs_image = os.path.abspath(image_path)
    abs_capture_dir = os.path.abspath(config.CAPTURE_DIR)
    if not abs_image.startswith(abs_capture_dir):
        return ""
    relative = os.path.relpath(abs_image, abs_capture_dir).replace(os.sep, "/")
    return f"/media/captures/{relative}"


# ─── Hotel MVP Endpoints ─────────────────────────────────────────────

@app.get("/api/hotel/summary")
def get_hotel_summary(month: Optional[str] = None, authenticated: dict = Depends(check_auth)):
    """Métricas del hotel hoy (entradas, salidas, visitas abiertas, etc.)."""
    store = HotelStore(config.HOTEL_DATABASE_PATH)
    try:
        if month and (len(month) != 7 or month[4] != '-' or not month[:4].isdigit() or not month[5:].isdigit()):
            raise HTTPException(422, "month debe tener formato YYYY-MM")
        return {**store.get_summary_stats(), **manual_operation(admin.summary,month)}
    finally:
        store.close()


@app.get("/api/hotel/status")
def get_hotel_status(authenticated: bool = Depends(check_auth)):
    """Lee el estado en tiempo real del runtime generado por el detector."""
    status_path = Path(config.BASE_DIR) / "data" / "runtime" / "hotel_status.json"
    if not status_path.is_file():
        return {"running": False, "message": "Detector status file missing."}
    try:
        with open(status_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        return {"running": False, "error": f"Failed to read status: {e}"}


@app.get("/api/hotel/cameras")
def get_hotel_cameras(authenticated: bool = Depends(check_auth)):
    """Obtiene la lista de cámaras y su estado desde el archivo runtime."""
    status_path = Path(config.BASE_DIR) / "data" / "runtime" / "hotel_status.json"
    if not status_path.is_file():
        return {"cameras": {}}
    try:
        with open(status_path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return {"cameras": data.get("cameras", {})}
    except Exception:
        return {"cameras": {}}


def enrich_event(ev):
    ev["evidence_url"] = _relative_evidence_url(ev.get("evidence_path"))
    ev["clip_url"] = _relative_clip_url(ev.get("clip_path"))
    return ev


def manual_operation(function, *args):
    try:
        return function(*args)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except FileExistsError as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/api/hotel/geometry-events")
def geometry_events(limit: int = Query(100, ge=1, le=500), authenticated: dict = Depends(check_auth)):
    with admin.connection() as conn:
        rows = conn.execute("SELECT * FROM geometry_events ORDER BY occurred_at DESC, rowid DESC LIMIT ?", (limit,))
        return [dict(row) for row in rows]


@app.get("/api/hotel/events")
def get_hotel_events(
    page: int = 1, page_size: int = 25, date_from: Optional[str] = None,
    date_to: Optional[str] = None, camera: Optional[str] = None,
    event_type: Optional[str] = None, plate: Optional[str] = None,
    room: Optional[int] = None, review_required: Optional[bool] = None,
    plate_status: Optional[str] = None, month: Optional[str] = None,
    movement: Optional[str] = None, status: Optional[str] = None,
    authenticated: dict = Depends(check_auth)
):
    page, page_size = max(1, page), max(1, min(100, page_size))
    with admin.connection() as c:
        rows = admin.events(c)
    if month:
        _, (start, end) = manual_operation(canonical.query,None,month)
        rows = [e for e in rows if start <= canonical.epoch(e["occurred_at"]) < end]
    if date_from:
        rows = [e for e in rows if e["occurred_at"] >= date_from]
    if date_to:
        end = date_to + "T23:59:59.999999" if len(date_to) == 10 else date_to
        rows = [e for e in rows if e["occurred_at"] <= end]
    for key, value in (("camera_id", camera), ("event_type", event_type), ("room_number", room),
                       ("review_required", review_required), ("plate_status", plate_status)):
        if value is not None and value != '':
            rows = [e for e in rows if e[key] == value]
    if movement:
        rows = [e for e in rows if e.get("movement") == movement.upper()]
    if status:
        wanted = status.upper()
        rows = [e for e in rows if ("COMPLETED" if e.get("visit_id") else "REQUIRES_REVIEW" if e.get("review_required") else "UNPAIRED") == wanted]
    if plate:
        term = ''.join(plate.upper().split()).replace('-', '')
        rows = [e for e in rows if term in (e["plate"] or "").upper().replace('-', '').replace(' ', '')]
    total = len(rows)
    return {"events": [enrich_event(e) for e in rows[(page-1)*page_size:page*page_size]],
            "total": total, "page": page, "page_size": page_size, "pages": (total+page_size-1)//page_size}


@app.get("/api/hotel/events/entries/unpaired")
def unpaired_entries(authenticated: dict = Depends(check_auth)):
    return {"events": [enrich_event(e) for e in admin.unpaired("entries")]}


@app.get("/api/hotel/events/exits/unpaired")
def unpaired_exits(entry_event_id: Optional[str] = None, authenticated: dict = Depends(check_auth)):
    rows = manual_operation(admin.unpaired, "exits", entry_event_id)
    return {"events": [enrich_event(e) for e in rows]}


@app.get("/api/hotel/events/{event_id}")
def get_hotel_event_detail(event_id: str, authenticated: dict = Depends(check_auth)):
    with admin.connection() as c:
        ev = manual_operation(admin.event, c, event_id)
        ev["audit_logs"] = [dict(r) for r in c.execute(
            """SELECT a.*,a.created_at AS changed_at,u.username AS changed_by,
                      'plate' AS field_name FROM audit_log a JOIN users u ON u.id=a.user_id
               WHERE a.entity_type='event' AND a.entity_id=? ORDER BY a.id DESC""", (event_id,))]
        ev["legacy_audit_logs"] = [dict(r) for r in c.execute(
            "SELECT * FROM hotel_event_audit WHERE event_id=? ORDER BY changed_at DESC", (event_id,))]
    diagnostics = json.loads(ev.get("ocr_diagnostics_json") or "{}")
    for frame in diagnostics.get("frames", []):
        frame["evidence_url"] = _relative_evidence_url(frame.pop("evidence_path", None))
    ev["ocr_diagnostics"] = diagnostics
    return enrich_event(ev)


class PlatePayload(BaseModel):
    model_config = {"extra": "forbid"}
    plate: str = Field(min_length=1, max_length=128)


@app.patch("/api/hotel/events/{event_id}")
def patch_hotel_event(event_id: str, payload: PlatePayload, authenticated: dict = Depends(check_auth)):
    ev = manual_operation(admin.correct_plate, event_id, payload.plate, authenticated)
    return {"success": True, "event": enrich_event(ev)}


@app.post("/api/hotel/events/{event_id}/review")
def review_hotel_event(event_id: str, authenticated: dict = Depends(check_auth)):
    with admin.connection() as c, c:
        c.execute("BEGIN IMMEDIATE")
        original = manual_operation(admin.event, c, event_id)
        c.execute("UPDATE hotel_vehicle_events SET review_required=0,reviewed_at=?,reviewed_by=? WHERE event_id=?",
                  (admin.now(), authenticated["username"], event_id))
        admin.audit(c, authenticated["id"], "EVENT_REVIEWED", "event", event_id, original["review_required"], 0)
    return {"success": True}


@app.post("/api/hotel/export")
def post_hotel_export(authenticated: bool = Depends(check_auth)):
    """Fuerza la generación física del archivo Excel."""
    store = HotelStore(config.HOTEL_DATABASE_PATH)
    try:
        excel_path = os.path.join(config.BASE_DIR, "data", "reportes", "control_vehiculos.xlsx")
        exporter = HotelExcelExporter(store, excel_path)
        exporter.export()
        return {"success": True, "path": "/downloads/control_vehiculos.xlsx"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Export failed: {e}")
    finally:
        store.close()


CommandKey = Annotated[Optional[str], Header(alias="Idempotency-Key", min_length=1, max_length=128)]


class AssociationPayload(BaseModel):
    model_config = {"extra": "forbid"}
    entry_event_id: str = Field(min_length=1, max_length=128)
    exit_event_id: str = Field(min_length=1, max_length=128)


@app.post("/api/hotel/visits/associate")
def associate_visit(
    payload: AssociationPayload, authenticated: dict = Depends(check_auth), token: CommandKey = None
):
    visit = manual_operation(
        admin.associate, payload.entry_event_id, payload.exit_event_id, authenticated, token
    )
    return {"success": True, "visit": visit}


@app.get("/api/hotel/visits")
def get_hotel_visits(
    page: int = 1, page_size: int = 25, authenticated: dict = Depends(check_auth), month: Optional[str] = None
):
    page, page_size = max(1, page), max(1, min(page_size, 100))
    with admin.connection() as c:
        c.execute("BEGIN")
        sql, args = manual_operation(canonical.query, "visits_completed", month)
        total = c.execute("SELECT count(*)" + sql, args).fetchone()[0]
        visits = [
            dict(r)
            for r in c.execute(
                "SELECT association_id AS id,id AS canonical_id,entry_event_id,exit_event_id,'COMPLETED' AS status,linked_by_user_id,linked_at,linked_at AS created_at,linked_at AS updated_at"
                + sql
                + " ORDER BY instant DESC,id LIMIT ? OFFSET ?",
                [*args, page_size, (page - 1) * page_size],
            )
        ]
        for v in visits:
            v["entry"] = enrich_event(admin.event(c, v["entry_event_id"]))
            v["exit"] = enrich_event(admin.event(c, v["exit_event_id"]))
    return {"visits": visits, "total": total, "page": page, "pages": (total + page_size - 1) // page_size}


@app.get("/api/hotel/visit-cases/indicators")
def visit_indicators(month: Optional[str] = None, authenticated: dict = Depends(check_auth)):
    with admin.connection() as c:
        c.execute("BEGIN")
        return manual_operation(canonical.indicators, c, month)


def canonical_item(c, row):
    item = dict(row)
    item.update(
        state=canonical.state(row),
        plate_original=row["plate"],
        plate=row["plate_effective"],
        identification_status=(
            "SIN_PLACA_MANUAL"
            if row["plate_removed"]
            else "CORREGIDA_MANUALMENTE" if row["plate_manual"] else row["plate_status"]
        ),
    )
    return item


@app.get("/api/hotel/visit-cases")
def visit_cases(
    filters: Annotated[visit_queries.HistoryFilters, Query()], authenticated: dict = Depends(check_auth)
):
    sql, args = manual_operation(visit_queries.selection, filters)
    with admin.connection() as c:
        c.execute("BEGIN")
        total = c.execute("SELECT count(*)" + sql, args).fetchone()[0]
        result = visit_queries.rows(c, filters, filters.page_size, (filters.page - 1) * filters.page_size)
        return dict(
            visits=[
                dict(
                    r,
                    identification_status=(
                        "SIN_PLACA_MANUAL"
                        if r["plate_removed"]
                        else "CORREGIDA_MANUALMENTE" if r["plate_manual"] else r["plate_status"]
                    ),
                )
                for r in result
            ],
            total=total,
            page=filters.page,
            page_size=filters.page_size,
        )


@app.post("/api/hotel/reports/visits")
def visit_report(filters: visit_queries.Filters, authenticated: dict = Depends(check_auth)):
    with admin.connection() as c:
        c.execute("BEGIN")
        data, count = manual_operation(visit_queries.excel, c, filters)
    return Response(
        data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="visitas.xlsx"', "X-Visit-Count": str(count)},
    )


def ocr_detail(raw):
    try:
        data = json.loads(raw or "{}")
    except (TypeError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    frames = data.get("frames")
    return data.get("engine_status"), [f if isinstance(f, dict) else {} for f in frames] if isinstance(
        frames, list
    ) else []


def event_media(ev):
    from urllib.parse import quote

    prefix = "/api/hotel/evidence/" + quote(ev["event_id"], safe="") + "/"
    engine, raw_frames = ocr_detail(ev.get("ocr_diagnostics_json"))
    frames = [
        dict(
            frame_id=f.get("frame_id"),
            captured_at=f.get("captured_at"),
            evidence_url=prefix + str(i) if f.get("evidence_path") else None,
        )
        for i, f in enumerate(raw_frames)
    ]
    fields = (
        "event_id",
        "event_type",
        "occurred_at",
        "camera_id",
        "plate_status",
        "verification_status",
        "plate",
        "plate_manual",
        "plate_removed",
        "plate_original",
        "plate_confidence",
        "plate_candidates",
        "notes",
    )
    return {
        **{k: ev.get(k) for k in fields},
        "evidence_url": prefix + "photo" if ev["evidence_path"] else None,
        "clip_url": prefix + "clip" if ev["clip_path"] else None,
        "clip_status": ev.get("clip_status"),
        "clip_error": ev.get("clip_error"),
        "ocr_diagnostics": {"engine_status": engine, "frames": frames},
    }


def editable_event(c, key):
    snapshot = canonical.record_snapshot(c, key)
    media = event_media(admin.event(c, key))
    media.update(
        movement_class=snapshot["kind"],
        movement_original=snapshot["movement_original"],
        room_number=snapshot["room_number"],
        correction_reason=c.execute(
            "SELECT reason FROM event_record_corrections WHERE event_id=?", (key,)
        ).fetchone(),
        association=canonical.active_link(c, key),
        association_candidates=canonical.association_options(c, key),
    )
    if media["correction_reason"]:
        media["correction_reason"] = media["correction_reason"][0]
    return media


@app.get("/api/hotel/evidence/{key}/{part}")
def visit_media(key: str, part: str, authenticated: dict = Depends(check_auth)):
    with admin.connection() as c:
        if part == "room":
            row = c.execute("SELECT evidence_path FROM visit_rooms WHERE id=?", (key,)).fetchone()
            path = row[0] if row else None
        else:
            e = manual_operation(admin.event, c, key)
            if part in ("photo", "clip"):
                path = e["clip_path" if part == "clip" else "evidence_path"]
            else:
                _, frames = ocr_detail(e["ocr_diagnostics_json"])
                path = (
                    frames[int(part)].get("evidence_path")
                    if part.isascii() and part.isdecimal() and len(part) < 8 and int(part) < len(frames)
                    else None
                )
    if not path:
        raise HTTPException(404, "Evidencia no disponible")
    root = Path(config.BASE_DIR) / "data/clips" if part == "clip" else Path(config.CAPTURE_DIR)
    target = Path(path).resolve()
    _verify_path_safe(root.resolve(), target)
    return FileResponse(target, media_type="video/mp4" if part == "clip" else "image/jpeg")


def room_detail(row, anchor=None):
    data = dict(row)
    path = data.pop("evidence_path", None)
    data["evidence_url"] = (
        f"/api/hotel/evidence/{row['id']}/room" if path else anchor if row["evidence_event"] else None
    )
    return data


@app.get("/api/hotel/visit-cases/{key}")
def visit_case(key: str, authenticated: dict = Depends(check_auth)):
    with admin.connection() as c:
        c.execute("BEGIN")
        if key.startswith("room-review:"):
            room_id = key.removeprefix("room-review:")
            rooms = c.execute(
                """SELECT * FROM visit_rooms WHERE visit_id IS NULL AND (camera,session,track) IN
                            (SELECT camera,session,track FROM visit_rooms WHERE id=? AND visit_id IS NULL)
                            ORDER BY instant,id""",
                (room_id,),
            ).fetchall()
            if not rooms:
                raise HTTPException(404, "Observación inexistente")
            return dict(
                id=key,
                state="HABITACION_SIN_ASIGNAR",
                rooms=[room_detail(x) for x in rooms],
            )
        r = manual_operation(canonical.case, c, key)
        item = canonical_item(c, r)
        ids = list(dict.fromkeys(x for x in (key, r["exit_event_id"]) if x))
        item["events"] = [editable_event(c, x) for x in ids]
        item.pop("evidence_path", None)
        anchor_evidence = item["events"][0]["evidence_url"]
        item["rooms"] = [
            room_detail(x, anchor_evidence)
            for x in c.execute("SELECT * FROM visit_rooms WHERE visit_id=? ORDER BY instant,id", (key,))
        ]
        item["history"] = [
            dict(x)
            for x in c.execute(
                "SELECT * FROM visit_history WHERE visit_id IN (?,?) ORDER BY id", (key, r["exit_event_id"])
            )
        ]
        item["corrections"] = [
            dict(x)
            for x in c.execute(
                "SELECT * FROM audit_log WHERE entity_type='event' AND entity_id IN (?,?) ORDER BY id",
                (key, r["exit_event_id"]),
            )
        ]
        return item


class RoomPayload(BaseModel):
    room_number: int = Field(gt=0)


class ExceptionalPayload(BaseModel):
    reason: str = Field(min_length=1, max_length=512)


class RecordEditPayload(BaseModel):
    model_config = {"extra": "forbid"}
    plate: str = Field("", max_length=64)
    plate_confirmed: bool = False
    movement_class: Literal["entry", "exit", "unknown"]
    room_number: int | None = Field(None, gt=0)
    reason: str = Field(min_length=1, max_length=512)
    confirm_impact: bool = False
    association_event_id: str | None = Field(None, min_length=1, max_length=128)


def record_edit_operation(function, key, payload, authenticated, token=None):
    try:
        args = (key, payload.model_dump(), authenticated)
        return manual_operation(function, *args, token) if token is not None else manual_operation(function, *args)
    except canonical.AssociationImpactError as exc:
        raise HTTPException(
            409,
            {
                "code": "ASSOCIATION_IMPACT_CONFIRMATION_REQUIRED",
                "message": str(exc),
                "impact": exc.impact,
            },
        ) from exc


@app.post("/api/hotel/visit-cases/{key}/edit-preview")
def preview_visit_record(
    key: str, payload: RecordEditPayload, authenticated: dict = Depends(check_auth)
):
    return {"success": True, "preview": record_edit_operation(admin.preview_record_edit, key, payload, authenticated)}


@app.patch("/api/hotel/visit-cases/{key}/edit")
def edit_visit_record(
    key: str,
    payload: RecordEditPayload,
    authenticated: dict = Depends(check_auth),
    token: CommandKey = None,
):
    result = record_edit_operation(admin.edit_record, key, payload, authenticated, token)
    return {"success": True, "result": result}


def case_write(actor, function, *args, token=None):
    with admin.connection() as c, c:
        c.execute("BEGIN IMMEDIATE")
        manual_operation(
            canonical.command, c, actor, token, [function.__name__, *args], lambda: function(c, *args)
        )
    return {"success": True}


@app.patch("/api/hotel/visit-cases/{key}/room")
def correct_visit_room(
    key: str, payload: RoomPayload, authenticated: dict = Depends(check_auth), token: CommandKey = None
):
    return case_write(authenticated["id"], canonical.change_room, key, payload.room_number, authenticated["id"], token=token)


@app.post("/api/hotel/visit-cases/{key}/room-observations/{observation}")
def link_room_observation(
    key: str, observation: int, authenticated: dict = Depends(check_auth), token: CommandKey = None
):
    return case_write(authenticated["id"], canonical.link_room, key, observation, authenticated["id"], token=token)


@app.patch("/api/hotel/visit-cases/{key}/plate")
def correct_visit_plate(
    key: str, payload: PlatePayload, authenticated: dict = Depends(check_auth), token: CommandKey = None
):
    return {
        "success": True,
        "event": manual_operation(admin.correct_plate, key, payload.plate, authenticated, True, token),
    }


@app.post("/api/hotel/visit-cases/{key}/review")
def confirm_visit_review(key: str, authenticated: dict = Depends(check_auth), token: CommandKey = None):
    return case_write(authenticated["id"], canonical.review, key, authenticated["id"], token=token)


@app.post("/api/hotel/visit-cases/{key}/exceptional-close")
def close_visit_exceptionally(
    key: str, payload: ExceptionalPayload, authenticated: dict = Depends(check_auth), token: CommandKey = None
):
    if authenticated["role"] != "admin":
        raise HTTPException(403, "Requiere administración")
    if not payload.reason.strip():
        raise HTTPException(422, "Se requiere un motivo")
    return case_write(authenticated["id"], canonical.exceptional, key, authenticated["id"], payload.reason.strip(), token=token)


@app.get("/api/hotel/visits/{visit_id}")
def get_hotel_visit_detail(visit_id: int, authenticated: dict = Depends(check_auth)):
    with admin.connection() as c:
        row = c.execute(
            "SELECT *,entry_event_id AS canonical_id,'COMPLETED' AS status,CASE WHEN origin IN ('manual','historical_manual') THEN CAST(actor AS INTEGER) END linked_by_user_id,created_at AS linked_at,created_at AS updated_at FROM visit_links WHERE revoked_at IS NULL AND id=?",
            (visit_id,),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Visita no encontrada.")
        return {
            **dict(row),
            "entry": enrich_event(admin.event(c, row["entry_event_id"])),
            "exit": enrich_event(admin.event(c, row["exit_event_id"])),
        }


@app.delete("/api/hotel/visits/{visit_id}/association")
def unlink_visit(visit_id: int, authenticated: dict = Depends(check_auth), token: CommandKey = None):
    manual_operation(admin.unlink, visit_id, authenticated, token)
    return {"success": True}


@app.post("/api/hotel/rebuild-visits")
def post_rebuild_visits(authenticated: dict = Depends(check_auth)):
    raise HTTPException(409, "Las visitas se confirman manualmente. Usa Asociar salida o Desasociar.")


# ─── Servicios Seguros de Archivos y Snapshots ───────────────────────

@app.get("/media/captures/{camera_id}/{date_dir}/{filename}")
def get_capture(camera_id: str, date_dir: str, filename: str, authenticated: bool = Depends(check_auth)):
    """Transmite una foto de evidencia con protección de path traversal."""
    base = Path(config.CAPTURE_DIR).resolve()
    target = (base / camera_id / date_dir / filename).resolve()
    _verify_path_safe(base, target)
    return FileResponse(target, media_type="image/jpeg")


@app.get("/media/clips/{camera_id}/{date_dir}/{filename}")
def get_clip(camera_id: str, date_dir: str, filename: str, authenticated: bool = Depends(check_auth)):
    """Transmite un clip de video MP4 con protección de path traversal."""
    base = Path(config.BASE_DIR).resolve() / "data" / "clips"
    target = (base / camera_id / date_dir / filename).resolve()
    _verify_path_safe(base, target)
    return FileResponse(target, media_type="video/mp4")


@app.get("/downloads/control_vehiculos.xlsx")
def download_excel(authenticated: bool = Depends(check_auth)):
    """Permite la descarga segura del reporte administrativo de excel."""
    base = Path(config.BASE_DIR).resolve() / "data" / "reportes"
    target = (base / "control_vehiculos.xlsx").resolve()
    _verify_path_safe(base, target)
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Report Excel not generated yet.")
    return FileResponse(
        target,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename="control_vehiculos.xlsx"
    )


@app.get("/api/hotel/cameras/{camera_id}/snapshot")
def get_camera_snapshot(camera_id: str, authenticated: bool = Depends(check_auth), allow_stale: bool = False):
    """Servicio para retornar la imagen en tiempo real capturada por el detector."""
    try:
        validate_runtime_camera(camera_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Cámara inválida.")
    target = runtime_snapshot_path(camera_id).resolve()
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Snapshot todavía no disponible.")
    info = snapshot_info(camera_id)
    if not info.available or not is_valid_jpeg(target):
        raise HTTPException(status_code=404, detail="Snapshot inválido.")
    if info.stale and not allow_stale:
        raise HTTPException(status_code=503, detail="Snapshot desactualizado.")
    return FileResponse(
        target,
        media_type="image/jpeg",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate",
            "X-Snapshot-Stale": str(info.stale).lower(),
            "Last-Modified": datetime.fromtimestamp(target.stat().st_mtime).strftime("%a, %d %b %Y %H:%M:%S GMT"),
        },
    )


@app.get("/api/hotel/cameras/{camera_id}/snapshot/status")
def get_camera_snapshot_status(camera_id: str, authenticated: bool = Depends(check_auth)):
    try:
        info = snapshot_info(camera_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="Cámara inválida.")
    return info.__dict__


# ─── Auxiliares de Seguridad y URLs ──────────────────────────────────

def _verify_path_safe(base: Path, target: Path) -> None:
    """Valida que el archivo solicitado resida dentro del directorio raíz permitido."""
    try:
        target.relative_to(base)
    except ValueError:
        raise HTTPException(status_code=403, detail="Path traversal access denied.")
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Requested media file not found.")


def _relative_evidence_url(evidence_path: Optional[str]) -> str:
    """Construye URL de API segura a partir de la ruta del archivo."""
    if not evidence_path:
        return ""
    abs_path = os.path.abspath(evidence_path)
    abs_capture_dir = os.path.abspath(config.CAPTURE_DIR)
    if not abs_path.startswith(abs_capture_dir):
        return ""
    relative = os.path.relpath(abs_path, abs_capture_dir).replace(os.sep, "/")
    return f"/media/captures/{relative}"


def _relative_clip_url(clip_path: Optional[str]) -> str:
    """Construye URL de API segura a partir de la ruta del archivo."""
    if not clip_path:
        return ""
    abs_path = os.path.abspath(clip_path)
    abs_clips_dir = os.path.abspath(os.path.join(config.BASE_DIR, "data", "clips"))
    if not abs_path.startswith(abs_clips_dir):
        return ""
    relative = os.path.relpath(abs_path, abs_clips_dir).replace(os.sep, "/")
    return f"/media/clips/{relative}"


@app.post("/api/hotel/visit-cases/{key}/flag")
def flag_visit(key: str, authenticated: dict = Depends(check_auth), token: CommandKey = None):
    def flag(c, key, actor):
        if not canonical.case(c, key)["pending"]:
            c.execute("UPDATE visit_cases SET review=1 WHERE id=?", (key,))
            canonical.record(c, key, "REVISION_SOLICITADA", actor)

    return case_write(authenticated["id"], flag, key, authenticated["id"], token=token)


class DisplaySettings(BaseModel):
    model_config = {"extra": "forbid"}
    page_size: int = Field(ge=1, le=100, strict=True)
    revision: int = Field(ge=0)


@app.get("/api/hotel/display-settings")
def display_settings(authenticated: dict = Depends(check_auth)):
    with admin.connection() as c:
        row = c.execute("SELECT id,page_size FROM display_settings ORDER BY id DESC LIMIT 1").fetchone()
        history = c.execute(
            "SELECT id,page_size,changed_at FROM display_settings ORDER BY id DESC LIMIT 20"
        ).fetchall()
    return dict(
        page_size=row["page_size"] if row else 20,
        revision=row["id"] if row else 0,
        timezone=str(canonical.ZONE),
        association_seconds=canonical.window(),
        track_seconds=canonical.window("HOTEL_VISIT_TRACK_MAX_SECONDS", 120),
        editable=authenticated["role"] == "admin",
        history=[dict(r) for r in history],
    )


@app.patch("/api/hotel/display-settings")
def save_display_settings(payload: DisplaySettings, authenticated: dict = Depends(check_auth)):
    if authenticated["role"] != "admin":
        raise HTTPException(403, "Requiere administración")
    with admin.connection() as c, c:
        c.execute("BEGIN IMMEDIATE")
        previous = c.execute("SELECT id,page_size FROM display_settings ORDER BY id DESC LIMIT 1").fetchone()
        if payload.revision != (previous[0] if previous else 0):
            raise HTTPException(409, "La configuración cambió. Recarga antes de editar.")
        c.execute(
            "INSERT INTO display_settings(page_size,actor) VALUES(?,?)",
            (payload.page_size, authenticated["id"]),
        )
        admin.audit(
            c,
            authenticated["id"],
            "DISPLAY_SETTINGS_CHANGED",
            "settings",
            "page_size",
            previous[1] if previous else 20,
            payload.page_size,
        )
    return display_settings(authenticated)


@app.get("/api/hotel/monitor")
def monitor(authenticated: dict = Depends(check_auth)):
    status = get_hotel_status(authenticated)
    path = Path(config.BASE_DIR) / "data/runtime/hotel_status.json"
    updated = path.stat().st_mtime if path.is_file() else 0
    if status.get("updated_at"):
        try:
            updated = min(updated, datetime.fromisoformat(status["updated_at"]).timestamp())
        except (TypeError, ValueError):
            updated = 0
    fresh = 0 <= time.time() - updated <= 30
    running = bool(fresh and status.get("running"))
    cams = {}
    for camera in ("A1", "A5"):
        c = status.get("cameras", {}).get(camera, {})
        snap = snapshot_info(camera)
        with admin.connection() as conn:
            last = conn.execute(
                """SELECT plate_status,occurred_at, CASE WHEN json_valid(ocr_diagnostics_json)
                   THEN json_extract(ocr_diagnostics_json,'$.engine_status') END engine_status
                   FROM hotel_vehicle_events WHERE camera_id=? ORDER BY occurred_at DESC LIMIT 1""",
                (camera,),
            ).fetchone()
        cams[camera] = {
            "last_reading": dict(last) if last else None,
            **{k: c.get(k) for k in ("capture_fps", "inference_fps", "geometry_configured", "geometry_features")},
            "connected": running and bool(c.get("connected")),
            "error": bool(c.get("last_error")),
            "snapshot": snap.__dict__,
        }
    return dict(
        running=running,
        updated_at=updated or None,
        cameras=cams,
        ocr_counts=status.get("ocr_session_counts") if fresh else None,
    )


@app.get("/api/hotel/visit-cases/{key}/available-exits")
def available_exits(key: str, page: int = Query(1, ge=1), authenticated: dict = Depends(check_auth)):
    with admin.connection() as c:
        c.execute("BEGIN")
        entry = manual_operation(canonical.case, c, key)
        if entry["kind"] != "entry" or entry["exit_event_id"] or entry["exceptional_reason"]:
            raise HTTPException(409, "La entrada ya no está disponible")
        rows = c.execute(
            """SELECT id,instant,camera_id,plate_effective plate
                            FROM current_visits WHERE kind='exit' AND instant>=?
                            ORDER BY instant,id LIMIT 26 OFFSET ?""",
            (entry["instant"], (page - 1) * 25),
        ).fetchall()
    return dict(exits=[dict(r) for r in rows[:25]], more=len(rows) > 25)
