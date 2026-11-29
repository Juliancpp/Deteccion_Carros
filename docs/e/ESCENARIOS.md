# Manifiesto local de aceptación

La clase de fuente determina qué afirmaciones admite la prueba. Los escenarios marcados como replay comienzan después de la detección. Los que ejercitan el dominio con eventos no miden precisión de visión. Las bases y medios generados pertenecen al directorio privado del ensayo.

| Fuente | Identidad o generador | Anotación previa |
|---|---|---|
| Video local de cámara de tráfico | data/videos/test.mp4, SHA-256 4a4f00da283781c89fdef525eeae99ed8c72167de2b73bf4e82a9b8cfbae6378 | 335 cuadros a aproximadamente 29,97 FPS. No hay transcripción de placas ni verdad de terreno para habitaciones del hotel. |
| Video compuesto etiquetado | scripts/build_release_crossings.py, índice 60 del video anterior, recorte y posiciones fijados en código | Un vehículo por escena. A1 cruza hacia dentro, A5 hacia fuera; una entrada y una salida huérfana esperadas, dos fotos y dos clips. Sin anotación de placa. El SHA de cada AVI queda en el manifiesto generado. |
| Replay para carga | scripts/validate_release_load.py, candidato recurrente por A1 y A5 cada 60 s | Un cruce de entrada y uno de salida por ronda. No hay habitación ni prueba suficiente para vincular la salida. Píxeles de prueba en la fuente y en el recorte OCR. IDs sintéticos y marcador de cámara. |
| Fixtures del reconocedor | tests/test_ocr_trace.py y tests/test_release_candidate.py | Confianza, carácter ambiguo, recorte y número de frames independientes conocidos. La matriz de confianza usa respuestas de motor inyectadas; el ensayo prolongado usa EasyOCR real. |
| Detecciones y trayectorias | tests/test_hotel_geometry.py, test_passage_corridor_detector.py y test_phase_d.py | Identidades, posiciones, bandas de cruce, detenciones y secuencia de aproximación controladas sin YOLO. |
| Replay canónico | tests/test_canonical_visits.py y tests/test_release_candidate.py | IDs técnicos, cámaras, instantes, correcciones y momentos de interrupción determinados. |
| Fixture de reproductor | tests/fixtures/visit-synthetic.mp4, SHA-256 ef8ea31307d3493236c00ab10e60af859d6ad2093b1f481f99a7eb779efa8f57 | Video reproducible en el detalle bajo sesión autenticada. |

## Matriz funcional

| Escenario | Resultado exigido | Prueba principal y alcance |
|---|---|---|
| Entrada, habitación y salida | Una visita completada, habitación 3, dos eventos y sus fotos. Una fila Excel. | test_visit_from_line_replay_to_dashboard_and_excel, desde admisión a SQLite, HTTP, navegador y Excel |
| Entrada sin placa | Mantener la entrada; vincular sin placa únicamente con continuidad suficiente | test_unreadable_plate_requires_same_session_camera_and_track, SQLite |
| Parcial | Lectura parcial conservada, foto protegida y revisión | test_partial_persisted_with_original_pixels_and_no_sensitive_log y recorrido completo del primer escenario |
| Confianza baja | PROBABLE con dos observaciones débiles; conservar originales | test_observed_text_decision, preprocesamiento y votación C1 |
| Salida huérfana | Una salida A5 sin asignación | Dos videos compuestos; SQLite, indicadores, reporte, clip y marcadores |
| Dos vehículos simultáneos | Tracks separados; ante dos entradas plausibles, salida pendiente | test_transitions_and_independent_tracks y test_unsafe_closures_remain_pending |
| Dos estancias con igual placa | Dos identidades, cada una con su salida | test_cycle_room_delivered_before_entry_and_consecutive_vehicles, SQLite |
| Cambio de habitación | Historial y precedencia de corrección manual | test_ambiguous_rooms_and_manual_precedence y test_browser_media_room_and_review |
| Asociación ambigua | Conservar huérfana y revisión | test_unsafe_closures_remain_pending y test_conflicting_legacy_sources_stay_separate |
| Retroceso | Un movimiento contrario al sentido requerido no confirma entrada | test_backward_motion_not_confirmed_for_forward_detector |
| Vehículo detenido | Cero confirmaciones adicionales por inmovilidad u oscilación | test_stationary_track_inside_corridor_does_not_confirm y test_jitter_near_line_does_not_duplicate_with_cooldown |
| Doble cruce entregado | Un evento por ID recibido dos veces; una visita en el caso vinculado | test_visit_from_line_replay_to_dashboard_and_excel |
| Reinicio durante la estancia | Mantener identidad, habitación corregida y correcciones posteriores | test_retry_after_restart_preserves_review_and_changes |
| Corrección manual posterior | Preservar OCR original, actor y valor corregido, visible tras recarga | test_browser_complete_flow, test_manual_lifecycle_and_evidence_preservation y test_restore_stopped_installation_with_pending_work_and_corrected_visit |
| Pérdida y recuperación de la fuente | Sesiones nuevas, separación de tracks, fotos y frames de clip | test_id_loss_reconnect_and_pending_ocr_are_isolated, test_clip_frames_are_scoped_to_capture_session, test_reconnect_after_read_failure_receives_frame |
| Recuperación de cola | Una visita por evento admitido y un solo registro espejo | test_release_crash_boundaries y recuperación del ensayo interrumpido con seis eventos |

El navegador, el reporte y los indicadores se verifican sobre la selección canónica compartida. Los escenarios de geometría sin evento tienen su oráculo en el detector; los escenarios de votos tienen su oráculo en C1. Solo el primer escenario de esta tabla recorre los cuatro consumidores administrativos con la misma visita etiquetada.

Para contrastar proyecciones de manera independiente se añadieron quince casos declarativos en [release-visits.json](../../tests/fixtures/release-visits.json). Para cada uno, test_labeled_visit_views escribe el replay en una base temporal, compara IDs y orden en el listado autenticado y en Excel, y lee en el navegador las cuatro tarjetas del mismo mes. Las filas de retroceso e inmovilidad verifican la proyección vacía después de que sus pruebas geométricas comprueban la supresión del cruce. La recuperación desde el spool dispone además del recorrido de integración y de los ensayos de terminación de proceso.


## Escenarios adicionales del backend durable

| Escenario | Resultado esperado |
|---|---|
| Interrupción antes de publicar MP4 | Recuperar reserva y completar o marcar revisión |
| Interrupción después de publicar | Recuperar archivo verificado sin duplicarlo |
| Interrupción antes de liberar reserva | Reconciliar resultado y liberar fotogramas |
| Escrituras SQLite concurrentes | Mantener integridad y evitar pérdida de admitidos |
| Bloqueo SQLite transitorio | Recuperación acotada y error explícito si se agota |
| Cierre ordenado | Drenar trabajos y confirmar parada limpia |
| Restauración en otra ruta | Recuperar evidencias y referencias OCR |
| Acceso multimedia sin sesión | Rechazar la solicitud |
| Carga sostenida de una hora | 120 eventos y clips, sin pérdida ni duplicación |

Los escenarios de recuperación se prueban con datos controlados.
No representan una certificación frente a cualquier fallo físico.
