# Fase G — dashboard y corrección integral de visitas

## Alcance y diagnóstico local

Punto de partida: `3a55238`, rama `fix/estabilizacion-integral`. La inspección se realizó solamente en la copia Fedora. No se consultó el panel público, cámaras, Ubuntu Server ni servicios de producción.

La versión desplegada ya tenía una fuente canónica (`visit_cases`, `visit_links`, `visit_rooms`), cuatro indicadores persistentes, historial, detalle autenticado, evidencias, Excel, controles CSRF e idempotencia. Las correcciones estaban fragmentadas: placa y habitación utilizaban formularios y endpoints distintos; la clasificación del movimiento no era editable; una corrección no reevaluaba sus asociaciones; y el motivo no era obligatorio. El frontend era funcional, pero conservaba una barra horizontal y una jerarquía visual básica.

## Arquitectura implementada

- Los eventos `hotel_vehicle_events` siguen siendo evidencia inmutable del detector. No se sobrescriben movimiento, placa original, notas, cámara, timestamp, fotografía ni clip.
- `event_record_corrections` guarda la clasificación humana vigente, motivo, usuario y fecha. `event_plate_corrections` sigue siendo la fuente de placa manual para conservar compatibilidad.
- `visit_cases.kind` representa la clasificación operativa efectiva. `visit_history` conserva cada transición y `audit_log` registra valores anteriores/nuevos y actor.
- Un registro sin lectura OCR puede clasificarse y recibir habitación sin inventar una placa; el campo vacío conserva el estado “sin placa”.
- El endpoint transaccional `PATCH /api/hotel/visit-cases/{event_id}/edit` aplica placa, movimiento, habitación, motivo y asociación con una clave idempotente.
- `POST /api/hotel/visit-cases/{event_id}/edit-preview` ejecuta las mismas reglas y revierte la transacción, de modo que el operador vea impacto y candidatos antes de confirmar.
- Las asociaciones puramente automáticas del detector conservan la regla estricta: candidato único, cronología dentro de la ventana, placa confiable, contexto corroborante (habitación o continuidad de track) y evidencia disponible.
- Una placa confirmada explícitamente por un operador habilita una reconciliación distinta: pareja única con la misma placa confiable, cronología y estancia válidas y sin conflictos. Esta modalidad no exige tracking, habitación coincidente ni archivos multimedia.
- Las asociaciones previas incompatibles producen `409 ASSOCIATION_IMPACT_CONFIRMATION_REQUIRED`; solo una segunda petición explícitamente confirmada puede revocarlas.
- Los índices únicos parciales de `visit_links` siguen garantizando como máximo un vínculo activo por entrada y salida. `BEGIN IMMEDIATE` serializa correcciones concurrentes.
- Historial, indicadores y Excel continúan leyendo `current_visits`; no existe un contador ni una fuente paralela en JavaScript.

## Matriz de controles

| Área | Control | Handler / endpoint | Estado | Cobertura |
|---|---|---|---|---|
| Sesión | Cerrar sesión | `POST /api/auth/logout` | Funcional | regresión C3 |
| Navegación | Dashboard, Historial, Reportes, Cámaras, Configuración | hash router local | Funcional | Playwright escritorio/móvil |
| Dashboard | Cuatro indicadores | `GET /visit-cases/indicators` | Funcional, definición sin cambios | API + Playwright |
| Dashboard | Abrir listado desde indicador | `GET /visit-cases?category=…` | Funcional | API + Playwright |
| Dashboard | Periodo mensual | parámetros `month` | Funcional | regresión C3 |
| Historial | Búsqueda y filtros | `GET /visit-cases` | Funcional | regresión C3 |
| Historial | Paginación | `page`, `page_size` | Funcional | regresión C3 |
| Historial | Ver detalle | `GET /visit-cases/{id}` | Funcional | regresión C3 |
| Historial | Editar | `edit-preview`, `PATCH edit` | Corregido e integral | pruebas Fase G |
| Editor | Foto y clip | endpoints autenticados de evidencia | Funcional; estado vacío explícito | Playwright |
| Editor | Placa, movimiento, habitación | transacción canónica | Corregido | API + Playwright |
| Editor | Motivo obligatorio | validación Pydantic + HTML | Corregido | API + Playwright |
| Editor | Posibles asociaciones | reglas canónicas conservadoras | Corregido | API + Playwright |
| Detalle | Marcar/resolver revisión | endpoints canónicos | Funcional | regresión C3 |
| Detalle | Asociación/desasociación | endpoints canónicos | Funcional | regresión C3 + G |
| Detalle | Cierre excepcional | endpoint admin | Funcional | regresión C3 |
| Reportes | Generar/descargar Excel | `POST /reports/visits` | Funcional y consistente | API + Playwright |
| Cámaras | Estado y snapshots | monitor autenticado | Funcional, sin afirmar online por imagen vieja | regresión C3 |
| Configuración | Preferencia paginación/rollback | display settings | Funcional según rol | regresión C3 |

No quedan botones visibles sin handler. Los errores de API se presentan en la interfaz y los controles sensibles solicitan confirmación.

## Migración y rollback

La migración es aditiva: crea `event_record_corrections` y recrea únicamente la vista `current_visits` para exponer valores originales y efectivos. No elimina ni transforma filas históricas. La prueba de actualización abre una base con el esquema previo, conserva byte por byte la fila de evento, crea la tabla y verifica `PRAGMA integrity_check`.

Procedimiento propuesto para una futura Fase F autorizada:

1. Detener admisión de eventos de forma controlada y obtener backup consistente de SQLite, configuraciones y evidencias.
2. Verificar hash, tamaño, espacio libre y `PRAGMA integrity_check` sobre una copia.
3. Aplicar el código candidato y abrir primero una copia aislada para crear el objeto aditivo.
4. Ejecutar pruebas de humo de login, detalle, edición sin asociación, edición con conflicto, cuatro indicadores y Excel.
5. Si se aborta, restaurar código `3a55238`. La tabla nueva es ignorada por la versión anterior y puede permanecer; para rollback completo de datos, restaurar el backup consistente. Nunca eliminarla en caliente.
6. Rotar al backup solo con servicios detenidos y conservar la base fallida para análisis.

## Evidencia visual local

- `docs/screenshots/phase-g/fase-g-dashboard-escritorio.png`
- `docs/screenshots/phase-g/fase-g-editor-escritorio.png`
- `docs/screenshots/phase-g/fase-g-editor-movil.png`

Las capturas se generan desde fixtures locales mediante Playwright. No representan datos ni disponibilidad de producción.

## Resultado de validación

- Suite completa: **676 aprobadas, 2 omitidas**, 67,18 s.
- Suite focalizada de visitas/editor/dashboard: **49 aprobadas**.
- Suite nueva de Fase G: **13 escenarios** entre `tests/test_phase_g_records.py` y `tests/test_phase_g_dashboard.py`, incluidos API, concurrencia, migración y Playwright.
- JavaScript: `node --check web/app.js` aprobado.
- Python: compilación de `app` y pruebas nuevas aprobada.
- Integridad SQLite: `PRAGMA integrity_check = ok` en la prueba de actualización aditiva.
- Chromium local: escritorio 1440×960 y móvil 390×844, sin overflow horizontal.
- Firefox, WebKit, cámaras reales y servidor productivo: no ejecutados en esta fase.

## Riesgos pendientes

- La calidad óptica y el comportamiento con eventos reales de A1/A5 no se validan en esta fase local.
- El catálogo de habitaciones del Hotel Relax permanece limitado a las zonas configuradas 1–6. Cualquier ampliación requiere actualizar configuración y validación conjuntamente.
- La migración y el flujo deben repetirse sobre una copia reciente de producción antes de solicitar despliegue.
- El rediseño se valida con Chromium local; no implica certificación de Safari físico ni de dispositivos no probados.
