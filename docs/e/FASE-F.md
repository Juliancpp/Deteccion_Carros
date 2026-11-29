# Plan de Fase F · pendiente de autorización

**Estado operativo: NO-GO para producción.** La referencia de carga es el Ryzen. El Xeon, las imágenes A1/A5 y las credenciales activas requieren validación en la ventana autorizada. Responsable de operación, responsable de datos y responsable técnico deben poder detener la prueba y ordenar restauración.

## Antes de abrir la ventana

- Identificar las revisiones de código saliente y candidata, intérprete, lock de paquetes, hashes de pesos y unidades. Preparar ambos directorios de código sin sobreescribir el entorno anterior. Registrar versiones de FFmpeg y encoders. Verificar licencia de distribución de código, modelos y video antes de publicar material como open source.
- Definir quién puede leer medios, exportaciones, credenciales y copias. Verificar TLS, cookie Secure, CSRF, roles, aislamiento del puerto de Uvicorn y tratamiento de logs en cada proxy. Confirmar que nombres de archivos y filtros de búsqueda con placas quedan fuera de logs externos. El ejemplo Nginx es HTTP y necesita terminación TLS para operación real.
- Inventariar credenciales potencialmente expuestas desde 90eda91 y consumidores. Emitir reemplazos por instalación, actualizar el almacén privado y verificar el servicio con los nuevos valores antes de revocar los anteriores. Revisar clones, artefactos y copias. La retirada del índice en E protege el árbol actual. El historial distribuido requiere coordinación con todos los responsables para un eventual saneamiento. Registrar los resultados sin valores de secretos.
- Inventariar espacio libre para el histórico y sus copias, las cuatro SQLite y journals, clips, exportaciones, temporales y backlog OCR. La cuota de payload de la cola excluye páginas SQLite reutilizables y journals. Dimensionar también el almacenamiento de fallidos retenidos y asignar un responsable con plazo de revisión.
- Acordar un conjunto de cruces etiquetados A1/A5, con dirección, entrada, habitación, salida y verificabilidad de matrícula. Incluir mala iluminación, placa ausente, retroceso, vehículos simultáneos y maniobras cerca de la línea. Definir por adelantado con el cliente qué exactitud y cobertura son aceptables.

## Respaldo y ensayo de migración

1. Con permiso, detener la admisión y las mutaciones administrativas. Registrar hora de corte, jobs por estado, eventos, correcciones, conteos canónicos, cámaras y última visita abierta. Esperar el cierre de workers y FFmpeg. Confirmar que no existe otro dueño del spool.
2. En carpeta privada nueva, usar sqlite3.Connection.backup sobre cada base de eventos, hotel, cola de cruces y spool multimedia. Mantener coordinadamente quietos todos los escritores, incluidos los workers multimedia. Conservar rutas relativas, evidencias, configuraciones de geometría y cámaras, variables privadas, permisos, unidades y entorno anterior. Verificar SHA-256 de archivos y PRAGMA integrity_check y foreign_key_check cuando corresponda. Hacer una copia adicional de solo lectura.
3. Ejecutar scripts/reconcile_visits.py primero sin output sobre la copia. Generar otra copia con --output-copy. Comparar tablas antiguas y datos corregidos, indicadores y hojas Excel, ejecutar una segunda reconciliación y comprobar que no genera nuevos casos. Registrar explícitamente la revisión pendiente. Para el ensayo completo disponible, usar scripts/validate_release_history.py COPIA DIRECTORIO_NUEVO.
4. Restaurar en un directorio diferente y verificar que los paths absolutos históricos seguirán resolviendo en la raíz operativa. Una prueba histórica restauró las tres bases, configuración y foto en su ruta original, conservó correcciones de placa y habitación y recuperó un pendiente con los píxeles originales.
5. Preparar el entorno CPU por separado. Usar Python 3.12, el lock verificado y scripts/setup_cpu_environment.sh. Con wheelhouse aprobado, definir WHEELHOUSE y PYTHON_BIN apuntando al venv aislado. Ubicar pesos verificados antes de arrancar el detector y los modelos oficiales EasyOCR en su cache privada. Evitar la resolución amplia de dependencias y las pruebas sobre bases vivas de scripts/install_production.sh. Revisar las unidades ya sustituidas con systemd-analyze verify y sus usuarios, directorios, tiempos de parada y temporizador de retención.

## Prueba de humo y autorización de tráfico

- Arrancar con una instancia escritora y **3 FPS por cámara**. Comprobar usuarios, sesión, fotos, reproducción MP4 en dispositivos del cliente, acciones auditadas, consulta de mes en America/Guayaquil y concordancia de las cuatro tarjetas con listados y Excel.
- Verificar A1 y A5 individualmente y en simultáneo. Contrastar dirección, visibilidad de placa, habitación, timestamps, cruces esperados y persistidos, ID de visita y clip correcto. Examinar también extremos del clip y la cobertura entre entrada y habitación. No aceptar como recorrido completo un clip que tenga solo una parte de la maniobra.
- Medir captura, inferencia, FPS procesado, percentiles, CPU, RSS, disco, cola por estado, edad del más antiguo, rechazos y errores. Esperar que las ráfagas se drenen y contar los trabajos admitidos contra los persistidos y fallidos. Recuperar un reinicio controlado sobre el conjunto autorizado.
- Evaluar **5 FPS y HOTEL_TORCH_THREADS=2** como candidato solo tras validar el primer escalón. Registrar precisión y eventos por configuración sobre las mismas anotaciones. El objetivo de 6 FPS sigue siendo experimental.

## Aborto y rollback

Abortar ante pérdida de un evento admitido, duplicación canónica, cruce o habitación adjudicados a otro vehículo, evidencia ajena, acceso sin autorización, conteo o exportaciones inconsistentes, falla de integridad, disco insuficiente, cola que crece durante carga sostenible o imposibilidad de leer el backup. Frente a clips parciales recurrentes o FPS insuficiente, detener la promoción y conservar las muestras de diagnóstico.

Suspender escrituras, guardar por separado el estado posterior al corte, medios nuevos y cola completa. Retener ambos juegos hasta reconciliar eventos y correcciones nacidos durante el ensayo. Restaurar el código y entorno previos y el conjunto de bases, configuración y evidencias del mismo punto consistente, con rutas y permisos originales. Si la versión anterior desconoce el formato de la cola, recuperar los trabajos admitidos con la candidata en una copia aislada y reconciliar por ID antes de reabrir tráfico. No aplicar downgrade SQL destructivo ni mezclar una cola nueva con una base histórica anterior sin ese control. Verificar conteos, huellas, cuatro indicadores, evidencia y acceso. La rotación de credenciales sigue vigente durante el rollback.


## Requisitos adicionales del backend durable

El respaldo consistente debe incluir:

1. Base histórica de eventos.
2. Base canónica del hotel.
3. Base durable de cruces pendientes.
4. Base del spool de fotogramas multimedia.

Incluir también evidencias, configuración privada, geometrías,
unidades, permisos y el entorno anterior.

No copiar bases activas ignorando sus journals. Detener los
escritores y utilizar la API de respaldo SQLite.

E6.6 verificó las cuatro bases, 242 archivos multimedia,
reubicación de referencias y 480 respuestas HTTP autenticadas.

Antes de promover la candidata, conservar una copia externa
protegida y comprobar su restauración independiente.

El ensayo local definitivo de una hora no sustituye la
aceptación de las cámaras ni del hardware de producción.

## Restaurador validado y geometrías privadas

Antes de actualizar el repositorio en producción, respaldar
las geometrías privadas fuera del árbol de Git. La actualización
puede eliminar las versiones anteriormente rastreadas.

Restaurar las geometrías y verificar sus hashes y permisos
antes de iniciar el detector.

Para respaldos compatibles con el formato E6:

    python scripts/restore_release_backup.py BACKUP MANIFEST DESTINO

Después de aprobar la inspección:

    python scripts/restore_release_backup.py BACKUP MANIFEST DESTINO --apply

El destino debe ser nuevo y estar aislado.

Aceptar únicamente un informe PASS sin RESTORE_FAILED ni
RESTORE_IN_PROGRESS. Verificar las bases, referencias y medios
antes de habilitar tráfico.

El dry run no ejecuta la reubicación completa de referencias.
Utilizar exclusivamente respaldos estáticos y confiables.
No eliminar WAL con contenido ni copiar bases activas
ignorando sus archivos auxiliares.
