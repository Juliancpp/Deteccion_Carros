# Seguridad y dependencias de la candidata

**Bloqueo antes de producción.** El respaldo .env.backup_hotel_phase1 contenía campos sensibles no vacíos y estaba presente desde el commit 90eda91. Se retiró del índice con conservación de la copia privada local, modo 0600, y exclusión por .gitignore. Git conserva los objetos anteriores. El procedimiento para inventariar consumidores, rotar, validar acceso y revocar está en [el plan de Fase F](FASE-F.md). Solo los responsables pueden establecer si los valores previos siguen activos. No se rotaron credenciales ni se cambiaron remotos o historial.

- Se recorrieron las referencias Git disponibles y los blobs de texto de hasta 1 MiB buscando encabezados de claves privadas, prefijos de tokens, archivos de entorno sensibles y URLs RTSP con autenticación. La búsqueda del respaldo en el índice final dio cero entradas. Las coincidencias RTSP visibles en el árbol corresponden a ejemplos de documentación y fixtures de configuración y diagnóstico. Un escaneo por patrones tiene cobertura limitada para secretos opacos o externos.
- Los tres calibradores escriben copia y configuración con temporal privado, fsync y reemplazo atómico. El empaquetador **privado** aplica umask 077 desde su inicio. El paquete privado contiene secretos por diseño y requiere custodia separada de un paquete de código. Las plantillas del dashboard y del proxy evitan registrar la URL completa, que puede incluir matrículas en filtros. La configuración real de cada proxy es una comprobación de Fase F.
- Autenticación, autorización por rol, caducidad, CSRF, correcciones, acceso directo a medios y validación de rutas se comprobaron con SQLite temporal. Las tarjetas y las referencias de evidencia de la API canónica usan la sesión del operador. Las APIs de compatibilidad históricas pueden entregar más metadatos al operador autenticado que el detalle canónico. Deben quedar detrás de la misma autenticación. Los soportes de video crudo muestran el contexto completo de cámara y requieren los mismos permisos y retención que las fotografías OCR.
- Se verificaron nombres opacos y presentación temporal monótona en los MP4 de ensayo. La retención de medios se ejercitó en directorios desechables. Los trabajos fallidos conservan píxeles para recuperación y requieren seguimiento y resolución por un responsable. Registrar solo IDs opacos, estados, tiempos y totales en la bitácora de operación.

## Dependencias

En Fedora, el manifiesto tenía setuptools 78.1.0. El contraste con el catálogo OSV/PyPI encontró cinco fichas sobre ese paquete, incluidas fichas que comparten alias. El perfil actualizado fija 84.1.0. El wheel oficial se descargó al directorio local del ensayo. Su SHA-256 fue 5231689c6ac8156cd155cfb98c3fd6fb252c3e7e9bd3d78b64d3c55f132624c9. El entorno de trabajo .venv/cpu se conservó; el perfil corregido se instaló en .venv/e/clean.

Se descargó el catálogo completo sin enviar el inventario del hotel. La comparación se ejecutó en la PC sobre 78 distribuciones fijadas y 26.467 fichas activas del archivo indicado por hash en los dos informes. Se revisaron también los límites de versión antiguos de Torch con etiquetas de build. En esta instantánea el perfil final produjo cero coincidencias y cero intervalos sin interpretar. Esta medición cubre el ecosistema PyPI y el catálogo disponible. FFmpeg del sistema, los navegadores, bibliotecas nativas, nuevas publicaciones y el host Ubuntu requieren revisión independiente antes de desplegar. [Antes](dependencias-antes.json) · [Después](dependencias.json)

En la reconstrucción inicial se usaron wheels de la caché local y el Python preparado en Fase B. Para el pin de setuptools anterior se ensayó también una reconstrucción local a partir de los contenidos y hashes de RECORD; la candidata final utiliza el wheel oficial 84.1.0. La instalación consume el inventario transitivo completo con --no-deps. scripts/verify_cpu_environment.py comprueba importaciones, CPU, el único proveedor cv2, un recorrido JPEG y pip check. Se admite exclusivamente el mensaje conocido de EasyOCR 1.7.2 que declara opencv-python-headless, mientras el perfil usa opencv-python. Cualquier otro error detiene la validación.

## Instalaciones independientes

El código de la candidata no incluye el backup, las bases hoteleras, las imágenes de los ensayos ni los pesos. Partir de .env.example con valores propios para cada instalación. Los hashes de YOLO11n, CRAFT e inglés G2 se comprobaron localmente contra [el inventario C1](../../OCR_C1.md). La licencia del código del proyecto y los permisos para redistribuir pesos y material de video requieren confirmación del titular antes de una publicación open source. Los hashes aseguran identidad de archivos; por sí solos no acreditan procedencia jurídica.


## Protección adicional E6

Las bases SQLite, journals, archivos WAL/SHM, spool multimedia
y directorios de clips quedan excluidos de nuevas incorporaciones
a Git mediante las reglas de .gitignore.

La configuración de ejemplo utiliza una dirección TEST-NET
en lugar de la dirección operativa del DVR.

Los respaldos deben permanecer en directorios privados, con
acceso restringido y una política de retención definida.

La auditoría OSV local examinó 78 dependencias y 26467 avisos,
sin coincidencias detectadas. No cubre exhaustivamente el
sistema operativo, bibliotecas nativas ni servicios externos.

Las reglas de exclusión no eliminan archivos del historial Git.
La rotación de credenciales expuestas continúa siendo obligatoria.
