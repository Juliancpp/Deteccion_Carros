# Fase G.1 — reconciliación derivada de correcciones humanas

## Cambios implementados

- Se separó `eligible_auto`, utilizado por el detector, de `eligible_human`, utilizado solamente cuando existe una placa confirmada manualmente.
- La reconciliación humana admite una pareja única con la misma placa normalizada y confiable sin exigir habitación, tracking ni multimedia. La unicidad se comprueba en ambos sentidos: la entrada debe identificar únicamente esa salida y la salida únicamente esa entrada.
- Una salida posterior puede utilizar una placa manual previamente confirmada en la entrada. El flujo normal del detector conserva sus reglas estrictas para todos los demás casos.
- El editor incluye una confirmación explícita de placa. Una lectura OCR parcial no adquiere confiabilidad por modificar otro campo.
- Una placa confirmada como vacía queda operativamente `SIN_PLACA_MANUAL`; la observación OCR original y las correcciones anteriores no se eliminan.
- Al reclasificar una entrada como salida o sin resolver, la habitación deja de aparecer en API, historial y Excel. Las observaciones de habitación permanecen en `visit_rooms`, y una observación manual nula evita que reaparezcan al volver a entrada hasta que el operador seleccione otra.
- Los cierres excepcionales se excluyen de candidatos y no pueden reclasificarse implícitamente.
- Los vínculos creados cuando el detector encuentra posteriormente el evento conservan `actor=detector_after_manual_correction`. `linked_by_user_id` queda nulo para ese actor textual; el usuario que corrigió la placa permanece trazable mediante la corrección del evento.
- La validación distingue fixtures inequívocos de ambiguos. En particular, una salida corregida solo se asocia con una entrada confiable cuando esa entrada no tiene otra salida posterior compatible; el caso con dos salidas `ABC1234` permanece cubierto como revisión pendiente.
- La sustitución de `current_visits` está dentro de `BEGIN IMMEDIATE`/`COMMIT`: lectores concurrentes conservan la vista anterior hasta el commit y un fallo revierte el cambio. La creación continúa siendo idempotente.

## Archivos relevantes

- `app/hotel/visits.py` y `app/hotel/store.py`: reglas separadas, placa retirada, habitación operativa, migración transaccional y rollback ante error.
- `app/administration.py`: lectura efectiva de placa y persistencia auditada.
- `app/api.py` y `app/visit_dashboard.py`: fuente efectiva compartida por API, historial y Excel.
- `web/index.html` y `web/app.js`: confirmación explícita o retiro de placa.
- `tests/test_phase_g_records.py`: escenarios funcionales, consistencia y concurrencia.
- `tests/test_phase_g_dashboard.py`: interacción explícita del editor.

## Validación pendiente del usuario

Por restricción de Fase G.1, durante esta implementación no se ejecutaron pruebas, compilaciones, análisis estático ni comandos de validación. Los resultados anteriores de Fase G no constituyen evidencia para estos cambios.

Ejecutar manualmente, desde la raíz del repositorio:

```bash
.venv/cpu/bin/python -m pytest -q tests/test_phase_g_records.py tests/test_phase_g_dashboard.py
.venv/cpu/bin/python -m pytest -q tests/test_canonical_visits.py tests/test_dashboard_c3.py tests/test_dashboard_regression.py
.venv/cpu/bin/python -m pytest -q
.venv/cpu/bin/python -m compileall -q app tests/test_phase_g_records.py tests/test_phase_g_dashboard.py
node --check web/app.js
git diff --check
git status --short --branch
```

No hacer push ni despliegue hasta revisar los resultados y repetir la migración sobre una copia local autorizada y reciente de la base destinada al despliegue.
