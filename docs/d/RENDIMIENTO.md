# Fase D · Rendimiento y recuperación local

El objetivo de 5 FPS procesados por cámara se alcanzó durante una reproducción corta en Fedora 45, con el Ryzen 7 5700G y Python 3.12.16. La referencia fue el HEAD local 16dfb08, descendiente de 0df1c2f. Se creó la rama local fix/estabilizacion-integral desde ese HEAD para preservar los cambios documentales de C3. Los datos numéricos por cámara, muestras, hashes y distribuciones están en [mediciones.json](mediciones.json).

## Comparación con el mismo video y los mismos pesos

Dos decodificadores reprodujeron el mismo archivo local en tiempo real. El modelo compartido YOLO11n usó CPU y entrada de 480, y cada cámara mantuvo su propio ByteTrack. Cada escenario duró ocho segundos tras calentar el modelo. La captura rondó 30 FPS por cámara. FPS procesados cuenta resultados distintos observados por el consumidor. La CPU es tiempo de proceso dividido por tiempo de pared, donde 100 % equivale a un núcleo. RSS es el máximo muestreado del proceso. La muestra corta y el uso de un mismo video limitan la comparación.

| Objetivo por cámara | FPS antes A1 / A5 | FPS después A1 / A5 | CPU antes / después | RSS antes / después (MiB) | Fotogramas omitidos después A1 / A5 |
|---|---|---|---|---|---|
| 3 | 2,75 / 2,75 | 3,00 / 3,00 | 126 / 146 % | 566 / 567 | 207 / 208 |
| 4 | 3,62 / 3,62 | 4,00 / 4,00 | 172 / 183 % | 590 / 589 | 202 / 203 |
| 5 | 4,50 / 4,50 | 5,00 / 5,00 | 193 / 217 % | 607 / 637 | 196 / 197 |
| 6 | 5,25 / 5,25 | 6,00 / 5,87 | 228 / 250 % | 650 / 671 | 190 / 187 |

La planificación previa agregaba la duración de la inferencia al intervalo entre inicios. El coordinador ahora mide ese intervalo entre inicios, alterna cámaras y conserva por separado la hora de finalización. Los fotogramas omitidos incluyen el muestreo de una fuente más rápida que el detector. Las ventanas del video no produjeron cruces confirmados. Las pruebas con trayectorias sintéticas comprobaron el conteo en ambas cámaras a las cuatro frecuencias. Para medir sensibilidad y exactitud faltan cruces anotados representativos.

A 5 FPS, el ensayo adicional con dos hilos de PyTorch y entrada de 480 dio 5,00 / 5,00 FPS, 86 % de CPU y 575 MiB. Con entrada de 640 dio 5,00 / 4,87, 125 % y 594 MiB. Se mantuvieron los pesos, la resolución y los parámetros de inferencia predeterminados del servicio. En otra ejecución del runner completo de 65 segundos con archivos locales, las ventanas finales indicaron 4,9 / 5,0 FPS, 211 % CPU de proceso y un máximo acumulado de RSS de 974 MiB. Terminó con la cola vacía y exportó el Excel. Se requiere un ensayo prolongado con tráfico antes de dimensionar producción.

## Coste por etapa

| Etapa y condiciones | Muestras | p50 / p95 / p99 de pared (ms) |
|---|---:|---|
| Decodificar video local en OpenCV | 150 | 0,258 / 0,630 / 3,117 |
| Preprocesamiento YOLO, dos hilos, 480 | 80 | 0,648 / 0,939 / — |
| Red YOLO en la misma ejecución | 80 | 24,942 / 36,489 / — |
| Posprocesamiento YOLO | 80 | 0,418 / 0,554 / — |
| ByteTrack A1 / A5, mediana | 40 por cámara | 0,357 / 0,339 respectivamente |
| Evaluar cruces, baja ocupación | 80 | 0,009 / 0,012 / — |
| Dibujar overlay | 80 | 0,483 / 0,891 / — |
| Snapshot sintético en Btrfs | 100 | 3,799 / 5,724 / 23,131 |
| Insertar seis frames en la cola durable en Btrfs | 25 | 53,459 / 90,233 / — |
| Reclamar y completar un trabajo en Btrfs | 25 | 259,264 / 328,548 / — |
| Codificar clip sintético de 55 frames en Btrfs | 3 | 245,073 / — / — |

Se publican p95 desde 20 muestras y p99 desde 100. En tres codificaciones FFmpeg consumió en total 1,081 s de CPU hija. El clip de 16.178 bytes contiene cuadros sintéticos uniformes y su tamaño no permite estimar la retención de una cámara. EasyOCR real, con modelos locales y descargas deshabilitadas, procesó una imagen sintética con tres recortes y nueve invocaciones en 1,672 s de pared y 3,118 s de CPU. Los tiempos internos fueron 20,6 ms de localización, 21,1 ms de preprocesamiento y 1.630,6 ms de motor. La prueba mide coste, no precisión.

## Memoria y eventos durables

El analizador de habitación retenía frames completos después de finalizar el track. Con 400 tracks sintéticos quedaron 399 frames y 263 MiB de píxeles. La RSS pasó de 368 a 567 MiB entre los tracks 100 y 400. Con el cambio quedaron cero bytes de píxeles en los resultados históricos y la RSS rondó 305 MiB. Otra prueba con 6.000 identidades avanzó el reloj 16 h 40 min simuladas y terminó en 304,10 MiB frente a 303,89 MiB en la primera muestra. Este ensayo cubre la rotación del analizador.

El runner conserva candidatos OCR por calidad, con seis por track, TTL de 20 s, 32 tracks y 128 MiB por cámara. Limita a 64 los tracks finalizados por cámara y los retira por antigüedad a los 30 s. La copia del cruce y hasta cinco candidatos queda en SQLite al admitir el trabajo. La evicción previa a la admisión puede reducir los candidatos disponibles. Los valores configurables están en .env.example.

La cola usa una instancia escritora del runner, identificador estable del cruce, transacciones FULL y estados pending, processing, completed y failed. EasyOCR corre en un consumidor separado. Un reinicio devuelve los trabajos en processing a pending. El reintento de un evento ya persistido conserva la identidad canónica. Al completar se libera el contenido visual y se conserva el identificador. Cuatro intentos fallidos conservan el contenido para recuperación. Para inspeccionar la cola, ejecutar scripts/retry_failed_crossings.py con el directorio de la cola. La opción --retry requiere el runner detenido y vuelve a programar los fallidos.

El límite predeterminado es 128 trabajos y 512 MiB de contenido pendiente. La publicación síncrona puede retrasar la inferencia durante contención o ráfagas. Con 25 trabajos de seis frames 960×540 el archivo ocupó 233.697.280 bytes. La cuota excluye páginas reutilizables, identificadores completados y journal. Antes del commit de admisión, un corte, un bloqueo, disco lleno o cuota agotada pueden perder un cruce. Los rechazos quedan contados y registrados. La deduplicación cubre la repetición del mismo identificador. Cambiar timestamp o geometría puede generar otro identificador. Los fallidos requieren intervención y un plazo operativo de resolución para limitar la retención de imágenes.

## Video y línea amarilla

CameraClipBuffer limita tiempo, frames y bytes por cámara. ClipManager usa un codificador y ocho solicitudes en espera. La entrada incluye precruce y espera la confirmación de habitación dentro de una ventana configurable, limitada por el búfer. La salida incluye precruce y poscruce. La fotografía de asignación conserva evidencia adicional en la visita. Si la habitación se confirma tarde o el OCR agota la ventana disponible, la cobertura del recorrido puede ser parcial. Un apagado pierde los frames de video que solo estén en RAM.

En el sistema probado FFmpeg carecía del encoder libx264 y el encoder anterior falló al escribir en la tubería. La selección actual admite libx264 o libvpx-vp9 en MP4. Se comprobó decodificación local. Los archivos nuevos usan nombres opacos, temporales privados y publicación atómica. Tras reiniciar, ClipManager recupera una publicación terminada y marca la solicitud interrumpida sin archivo como fallida para revisión. Para Fase E hay que confirmar reproducción en los navegadores objetivo y permisos efectivos entre usuarios de servicio.

En .env.example la línea virtual horizontal de A1/A5 va de x=0,20 a x=0,80 a la altura y=0,55. VirtualLineDetector evalúa el cruce y MultiCameraCoordinator._draw_passage dibuja en amarillo la línea o la referencia de corredor según la configuración. HOTEL_PASSAGE_OVERLAY=0 oculta dicho dibujo. Las geometrías de habitaciones siguen su propio recorrido de renderizado. La prueba de píxeles y las trayectorias de dos cámaras comprueban la independencia del overlay y el conteo. La configuración efectiva de producción y la imagen reportada siguen pendientes de verificación autorizada.

## SQLite y privacidad

Sobre un backup aislado con 5.768 eventos, la página de 25 filas bajó de 22,230 / 23,306 / 23,521 ms a 0,238 / 0,268 / 0,290 ms en tmpfs (p50 / p95 / p99). Se eliminó un JOIN redundante y se añadió un índice aditivo de cronología. La mediana de indicadores se mantuvo cerca de 6 ms. En Btrfs, 100 commits individuales dieron p50 / p95 de 39,100 / 58,518 ms con DELETE y 3,698 / 26,412 ms con WAL. El checkpoint pasivo procesó 100 de 100 páginas, con 412.032 bytes de WAL previos. Los controles de integridad dieron ok y cero violaciones de claves foráneas. El experimento WAL se limita a la copia desechable.

El backup .env.backup_hotel_phase1 está versionado y contiene campos sensibles no vacíos. La regla export-ignore evita su inclusión en futuros git archive. El historial existente requiere remediación coordinada. En la fase autorizada, inventariar consumidores, generar credenciales de reemplazo, actualizar los servicios y verificar acceso antes de revocar las credenciales anteriores. Retirar el backup del índice y acordar el tratamiento de historial, clones y copias con sus responsables. Los nombres y resultados agregados aquí no incluyen placas. La prueba de retención usa archivos desechables, con la política del proyecto. No se ejecutó limpieza sobre archivos históricos.

## Reproducción y aceptación

Desde el checkout local con los pesos y el entorno preparados, seleccionar una copia SQLite autorizada de C2. Los archivos de trabajo de la prueba de disco se crearán bajo el volumen de la carpeta scratch. La copia indicada se abre en modo de lectura y los cambios se aplican a un nuevo backup temporal.

```sh
mkdir -p .venv/d/scratch
.venv/cpu/bin/python scripts/benchmark_phase_d.py --output .venv/d/fps-local.json
.venv/cpu/bin/python scripts/benchmark_phase_d.py --targets 5 --threads 2 --size 480 --output .venv/d/hilos-local.json
TMPDIR="$PWD/.venv/d/scratch" .venv/cpu/bin/python scripts/profile_phase_d.py --source-copy .venv/c2/history/final.db --output .venv/d/disco-local.json --ocr-models .venv/easyocr/model
.venv/cpu/bin/python scripts/profile_phase_d.py --source-copy .venv/c2/history/final.db --tracks 6000 --output .venv/d/memoria-local.json
```

Para comparar otra revisión, preparar una copia aislada de esa revisión con los mismos pesos, video y ambos scripts de medición. Ejecutar los comandos desde la raíz de cada copia con el mismo intérprete. Los hashes de pesos y video están en mediciones.json. Los grupos before y after registran el barrido inicial con los hilos por defecto de las bibliotecas. Los grupos threads2 y size640 identifican explícitamente el número de hilos.

La suite se ejecutó en una copia aislada del código con SQLite local desechable, entorno CPU y el Chromium local de Playwright. Comando desde esa copia:

```sh
PLAYWRIGHT_BROWSERS_PATH="$PWD/../../browsers" HOTEL_TEST_GUI=1 ./venv/bin/python -m pytest -ra --junitxml=../suite.xml
```

Resultado en Fedora: **279 aprobadas**, incluidas las 264 anteriores. Las 15 adicionales cubren terminación abrupta de proceso, reintento después de persistir, duplicados concurrentes, bloqueo SQLite, cuota, error de disco, evidencia recuperable, FFmpeg, recuperación de clips, OCR lento, memoria, retención y conteo a cuatro frecuencias. La suite previa cubre reconexión, frames inválidos, OCR, visitas y dashboard. Se probó terminación real de proceso y fallos de E/S inducidos por software. Sigue pendiente probar pérdida física de energía y durabilidad del dispositivo.

Para Fase E se necesita una copia restaurable también de la cola, espacio libre para journal y evidencias, permisos de las cuentas de captura y API, y un ensayo con cruces anotados, OCR y clips concurrentes. Medir antigüedad de pendientes, rechazos, recuperación y RSS durante tráfico sostenido. Validar 5 FPS y el margen de CPU en el Xeon solo durante la ventana autorizada. Mantener 6 FPS como ensayo.
