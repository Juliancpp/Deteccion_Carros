# Candidata local · Fase E

**NO-GO para desplegar.** La candidata conserva visitas y sus evidencias en las cargas controladas descritas aquí. Permanecen pendientes la revocación de credenciales expuestas, la evaluación óptica con cruces representativos del hotel y la aceptación del hardware Xeon. El informe separa el evento confirmado, su lectura OCR y la cobertura efectiva del video.

## Validación definitiva E5.9 — Backend durable

Esta ejecución sustituye como referencia de aceptación a los
ensayos anteriores de una hora. Los resultados anteriores se
conservan como antecedentes técnicos.

| Medida | Resultado |
|---|---|
| Duración | 3600,50 segundos |
| Eventos admitidos y persistidos | 120/120 |
| Clips READY verificados | 120/120 |
| Eventos perdidos, extras o duplicados | 0 |
| FPS efectivos A1 / A5 | 4,92 / 4,93 |
| CPU media del proceso | 125,1 % |
| RSS máxima | 1,096 GiB |
| Hilos PyTorch | 2 |
| Frames escritos en spool | 36001 |
| Frames descartados | 0 |
| Ciclos administrativos | 719 |
| Dashboard y Excel p50/p95/p99 | 23,81 / 33,44 / 39,91 ms |
| Integridad SQLite | 4/4 correctas |
| Trabajos pendientes al finalizar | 0 |
| Cierre limpio | PASS |

El backend durable persiste los fotogramas antes de completar
el procesamiento OCR. Las reservas protegen los intervalos
necesarios frente a la limpieza periódica.

La prueba utiliza cruces sintéticos admitidos sobre video local.
No acredita precisión óptica ni rendimiento sobre el Xeon.

### Regresión final E6

- 635 pruebas distintas aprobadas, incluidas las dos GUI
  ejecutadas separadamente.
- Chromium: 34 pruebas aprobadas.
- Firefox: 9 pruebas aprobadas.
- Auditoría OSV local: 78 dependencias, 26467 avisos,
  sin coincidencias ni revisiones manuales pendientes.
- WebKit y Safari físico pendientes.

### Restauración E6.6

- Cuatro bases SQLite respaldadas y restauradas.
- 242 archivos multimedia conservados.
- 246 archivos verificados mediante SHA-256.
- 600 actualizaciones de filas por columna para reubicar rutas.
- 480 respuestas HTTP multimedia verificadas.
- Autenticación y protección de evidencias verificadas.
- Concordancia entre SQLite, historial, indicadores y Excel.
- Ninguna referencia textual restante al directorio original
  en las cuatro bases de la copia reubicada.

La restauración fue aislada y utilizó datos sintéticos.
Las copias locales no sustituyen un respaldo externo.

## Resultado histórico de una hora real

En Fedora 45, Ryzen 7 5700G y Python 3.12.16, dos decodificadores locales, YOLO11n compartido, ByteTrack por cámara, EasyOCR CPU, FFmpeg, SQLite y el dashboard autenticado trabajaron simultáneamente. El ensayo inyectó una pareja de cruces por minuto sobre fotogramas marcados de A1 y A5. El proceso consultó la página y la API, y generó Excel cada cinco segundos. Otros ensayos locales coincidieron con parte de la medición. Una configuración de dos hilos fue verificada dentro del predictor.

| Medida | Resultado |
|---|---|
| Duración y muestras | 3.600,45 s de pared y 719 muestras |
| Procesados por cámara | A1 4,94 FPS; A5 4,94 FPS |
| Inferencia p50 / p95 / p99 | A1 27,52 / 42,51 / 52,87 ms; A5 27,85 / 42,89 / 51,84 ms |
| HTTP de dashboard, indicadores, listado y Excel juntos | 23,86 / 35,52 / 43,07 ms p50 / p95 / p99 |
| CPU y RSS | CPU del proceso 120,3 % de media, con 100 % por núcleo; RSS máxima muestreada 1.288,82 MiB, última 1.164,73 MiB |
| Búfer de candidatos y uso de disco | Máximo muestreado de 38.880.000 bytes de frames OCR; crecimiento del directorio privado 89.785.123 bytes |
| Cola | Hasta dos pendientes más procesando en las muestras, edad máxima observada 16,83 s, cero rechazos, cero pendientes al terminar |
| Eventos y clips | 120 esperados, admitidos y persistidos; cero extras y duplicados; 120 MP4 listos; cero temporales restantes |
| OCR | 1.344 invocaciones, 120 resultados parciales y cero errores técnicos. No hay una estimación de precisión del hotel |
| Identidad canónica | 60 entradas sin salida, 60 salidas sin entrada y 120 revisiones. Ninguno de los pares tenía prueba suficiente para vincularse |

Las medianas de RSS por ventanas consecutivas de diez minutos fueron 1.146, 1.145, 1.150, 1.154, 1.150 y 1.156 MiB. Los buffers controlados tienen límites explícitos. Esta curva mide la duración y la carga probadas. La CPU tabulada mide el proceso Python; los hijos FFmpeg ejecutan trabajo adicional. Las observaciones de cola cada cinco segundos pueden omitir un pico breve.

## Barrido local

Cada fila representa 50 segundos de admisión, cuatro eventos de prueba, dashboard y exportación concurrentes, con drenaje posterior. En las seis ejecuciones se persistieron los cuatro eventos y no se produjeron duplicados. Los percentiles completos por cámara, uso de disco y memoria están en [mediciones.json](mediciones.json).

| Objetivo / hilos | FPS procesados A1 / A5 | CPU del proceso | RSS máxima MiB | Clips listos |
|---|---|---:|---:|---:|
| 3 / 2 | 2,98 / 2,98 | 138 % | 1.129 | 4/4 |
| 4 / 2 | 3,96 / 3,96 | 149 % | 1.199 | 4/4 |
| 5 / 2 | 4,84 / 4,88 | 165 % | 1.245 | 4/4 |
| 6 / 2 | 5,92 / 5,92 | 175 % | 1.226 | 4/4 |
| 5 / 1 | 4,96 / 4,94 | 124 % | 1.252 | 2/4 |
| 5 / 4 | 4,90 / 4,88 | 251 % | 1.176 | 4/4 |

En el ensayo con un hilo, la edad observada llegó a 21,81 s. Para dos solicitudes, ya no había fotogramas de la sesión en el intervalo pedido. Los eventos y sus fotos quedaron persistidos y los dos clips se marcaron FAILED. Un número de FPS por sí solo habría ocultado la pérdida de cobertura. Si el hotel exige video continuo aun bajo retrasos de este orden, hace falta almacenar segmentos de video limitados en disco desde el cruce, antes del OCR, y volver a medir uso de disco y latencia.

## Visión, clips y trazabilidad

En un segundo ensayo se compusieron dos videos a partir del recorte de un vehículo de un frame identificado por hash. Se desplazó hacia lados opuestos de la línea en A1 y A5. Esta vez no se inyectaron detecciones ni eventos. YOLO, ByteTrack y el detector geométrico confirmaron **2 de 2 cruces**, con dirección correcta; se generaron dos filas técnicas, los casos independientes esperados, dos fotos y dos clips revisables. EasyOCR realizó 90 invocaciones sin error técnico. El ensayo requirió 31 s de captura y unos 19 s adicionales de drenaje. No existe verdad de terreno de placa hotelera en estas imágenes.

En los clips de la hora se decodificaron **3.220 fotogramas**. En los dos clips compuestos se decodificaron 35. Se verificaron timestamps de presentación crecientes, nombres opacos, referencia única y marcador de cámara en cada frame. Algunos clips de la hora duraron solo cuatro fotogramas. El video de prueba se rebobina aproximadamente cada once segundos; cada rebobinado crea una sesión nueva. Aislar sesiones evita usar video de una sesión posterior para completar un evento anterior. La captura de entrada se limita por confirmación de habitación o timeout y la salida por su ventana pre/post. El clip es de contexto: múltiples vehículos simultáneos pueden compartir imagen. La asociación individual se revisa también con evento, track y recorte. [Hora](clips-hora.json) · [Cruces compuestos](clips-opticos.json)

## Regresiones y recuperación

Se revisaron los cambios de 05d1207 a 186724b sobre ingestión OCR, modelo canónico, API, frontend, medios, Git e instalación. Se encontraron y corrigieron los siguientes defectos.

- El detector de línea producía ENTRADA/SALIDA, mientras el clasificador esperaba INWARD/OUTWARD. En un primer replay la base registró EVENTO_NO_RESUELTO. El consumidor ahora normaliza el cruce cuando falta una decisión del analizador. La regresión atraviesa SQLite, API, navegador y Excel.
- Ultralytics modificaba los hilos de CPU durante la inicialización del predictor. HOTEL_TORCH_THREADS permite fijarlos explícitamente tras dicha inicialización; el benchmark registra el valor observado en la inferencia.
- La ventana de clips antes se seleccionaba solo por cámara y hora. Ahora se filtra la sesión. En recuperación, un MP4 no vacío pero ilegible pasa a revisión. La parada reporta el hilo de clips que exceda su plazo, y el drenaje del consumidor dispone de más tiempo.
- Importar la API inicializaba la base espejo incluso si solo se necesitaban las visitas canónicas. La conexión al espejo ahora se abre al consultar las rutas históricas. SQLite canónico continúa siendo la fuente de los cuatro indicadores y el Excel filtrado.
- Se corrigieron la escritura de respaldos de calibración, el perfil de instalación CPU, las URLs en logs de las plantillas y la ubicación de StartLimitIntervalSec en las unidades. Las cuatro plantillas, renderizadas en una copia privada, pasaron systemd-analyze verify sin observaciones.
- La prueba que seleccionaba una fila por placa podía actuar antes de que terminara el filtro, especialmente en Firefox. Ahora espera el total esperado y selecciona el ID. La prueba de handlers usa observación de eventos DOM disponible en ambos motores.

Se probaron terminaciones reales de subproceso antes y después del commit de admisión, durante OCR, dentro de la transacción de la visita y antes del ACK. Otras pruebas terminaron el proceso después de codificar el temporal y después de publicar el archivo, antes de registrar su referencia. En el primer caso se limpió el temporal y se marcó revisión; en el segundo se recuperó el MP4 publicado y legible. Las pruebas existentes cubren cuota, disco lleno inducido, timeout de base bloqueada, corruptos, desconexión y fallos de motor.

En un ensayo temprano de sobrecarga, se persistieron dos de seis eventos antes de terminar. Al reabrir el spool se recuperaron cuatro pendientes: quedó un registro por cada uno de los seis eventos admitidos. Dos clips se conservaron y cuatro pasaron a revisión por pérdida del búfer RAM. La recepción durable comienza en el commit de SQLite; antes, el proceso puede perder el cruce. Un cambio de timestamp o geometría puede producir otro ID al reprocesar. El audio/video en memoria y la energía física del dispositivo tienen garantías distintas a las de la cola SQLite.

## Histórico, revisión y restauración

Se abrió en lectura una copia pre-C2, se generó un backup privado, se realizó dry-run, se reconcilió en una copia nueva y se repitió. **5.768 eventos conservados**, cuatro tablas preexistentes con las mismas filas y columnas originales, once tablas comparadas después de la segunda aplicación, cero nuevos vínculos, cero violaciones de claves foráneas e integridad correcta. Los cuatro listados y sus libros Excel coincidieron en IDs, orden y cantidad. La restauración del backup reprodujo el esquema y dump lógico original.

Resultado conservador: 2.868 entradas sin salida, 2.874 salidas sin entrada, 26 eventos sin clasificar, cero completadas y 5.768 casos de revisión; 247 eventos sin ruta de evidencia. Para revisión, abrir la tarjeta pendiente, escoger mes de America/Guayaquil, cámara y estado, usar paginación u ordenar por fecha, revisar prueba visual y corregir por ID con usuario individual. Resolver solo con evidencia suficiente. Una exportación filtrada permite distribuir lotes por mes y cámara a operadores autorizados. Revisión se solapa con las otras categorías. La restauración complementaria con datos sintéticos conservó la corrección auditada de placa y habitación, una foto, permisos de configuración, el espejo y un trabajo pendiente con sus píxeles.

## Reproducción

Desde la raíz en Fedora, con un intérprete CPU y pesos verificados, usar rutas nuevas en cada ejecución. Los videos, muestras y bases permanecen en directorios privados excluidos de Git.

```sh
.venv/cpu/bin/python scripts/build_release_crossings.py .venv/e/nuevos-videos
.venv/cpu/bin/python scripts/validate_release_load.py .venv/e/nueva-optica --seconds 31 --composites .venv/e/nuevos-videos --ocr-models .venv/easyocr/model
.venv/cpu/bin/python scripts/validate_release_load.py .venv/e/nueva-hora --seconds 3600 --threads 2 --fps 5 --ocr-models .venv/easyocr/model
.venv/cpu/bin/python scripts/validate_release_clips.py .venv/e/nueva-hora/hotel.db
.venv/cpu/bin/python scripts/validate_release_history.py .venv/c2/history/pre-c2.db .venv/e/nuevo-historico
.venv/cpu/bin/python scripts/audit_release_dependencies.py .venv/e/osv-pypi.zip requirements-fedora-baseline.txt
```

El barrido usa --seconds 50 --period 20 y combina FPS 3/4/5/6 con dos hilos y 5 FPS con uno y cuatro. Los resultados negativos se conservan. El procedimiento de suite aislada está en [Entorno local](../../ENTORNO_LOCAL.md); se usó el venv limpio como venv de la copia. Para Firefox se utilizó el motor local build 1511 con el controlador de prueba Playwright 1.59.0 de la caché separado del entorno 1.65.2 de Chromium. WebKit 2272 no pudo iniciar por incompatibilidad de bibliotecas, incluida ICU 74 ausente en Fedora. Safari físico queda sin probar.

## Bloqueos para la decisión

| Severidad | Condición y evidencia que permite cerrarla |
|---|---|
| Crítica | El respaldo sensible sigue en el historial previo. Confirmar rotación y revocación de los valores efectivos, con validación de usuarios de las credenciales. |
| Alta | Sin conjunto autorizado y anotado de cruces del hotel no se conoce exactitud, falsos positivos ni cobertura óptica A1/A5. Medir con las cámaras y geometrías efectivas antes de aceptar el producto. |
| Alta | Capacidad del Xeon y almacenamiento de video bajo ráfagas sin verificar. El ensayo con un hilo perdió dos ventanas de clip. La aceptación requiere límites de cobertura acordados y recuperación comprobada en la instalación objetivo. |
| Media | WebKit local incompatible, Safari físico pendiente, derechos de redistribución de código y pesos por confirmar. Comprobar navegadores usados y condiciones antes de publicación. |

[Manifiesto y escenarios](ESCENARIOS.md) · [Auditoría de seguridad](SEGURIDAD.md) · [Checklist y rollback de Fase F](FASE-F.md)


## Cierre definitivo de Fase E

- Suite integral: 647/647 pruebas aprobadas en 62,32 segundos.
- Cero fallos, errores u omisiones.
- Compilación Python y sintaxis JavaScript correctas.
- Restaurador automatizado: 12/12 pruebas aprobadas.
- Restauración completa: 246 archivos y cuatro bases SQLite.
- 600 referencias por columna reubicadas.
- Respaldo y copia restaurada: 246/246 hashes intactos cada uno.
- Geometrías A1/A5 aprobadas visualmente por el operador
  utilizando snapshots locales.
- Sin cambios de geometría requeridos por esta revisión.

La candidata queda validada localmente en Fedora CPU.
La autorización de producción continúa pendiente.


### Independencia de configuraciones privadas

- Geometrías originales conservadas con hashes intactos.
- Configuraciones reales excluidas del índice de Git.
- Ejemplos sintéticos disponibles para nuevas instalaciones.
- Regresión integral sin geometrías privadas: 647/647.
- El editor prioriza la configuración local.
- Los benchmarks utilizan configuraciones sintéticas.
- La privacidad del historial Git requiere revisión adicional.


## Cierre definitivo de la validación local

- Regresión final: 655/655 pruebas en 63 segundos.
- Restaurador endurecido: 20/20 pruebas.
- Restauración integral: 246 archivos y cuatro bases SQLite.
- Evidencias multimedia: 242 archivos.
- Referencias reubicadas: 600.
- Respaldo original conservado.
- Copia limpia sin WAL ni SHM adicionales.
- Geometrías privadas conservadas y excluidas de Git.
- Regresión previa sin geometrías privadas: 647/647.
- Carga sostenida de una hora previamente aprobada.
- Producción todavía no autorizada.

La restauración exige respaldos confiables, estáticos y
verificados. No garantiza publicación atómica ante cortes
eléctricos ni autenticidad criptográfica del manifiesto.
