# Aceros AZA · Cuarta entrega

## Primera ejecución en Windows
Usa Python 3.12 de 64 bits, con el lanzador py. Descomprime todo en una carpeta nueva. No extraigas sobre la entrega anterior. Haz doble clic en iniciar.bat para la ventana PySide6 o usa la ruta web siguiente, validada en modo servidor. La instalación de escritorio requiere una descarga de Qt. En el asistente escribe una contraseña nueva para admin, de 12 caracteres o más. Elige cargar la demo en el primer inicio. Nunca compartas .env.

## Ruta web recomendada para exponer
Desde la carpeta aceros_aza abre PowerShell y ejecuta una línea cada vez.

    py -3.12 -m venv .web
    .web\Scripts\python.exe -m pip install -r requirements-web.txt
    .web\Scripts\python.exe configurar.py
    .web\Scripts\python.exe demo.py
    .web\Scripts\python.exe -m src.main --server

En Linux sustituye py -3.12 por python3.12 y .web\Scripts\python.exe por .web/bin/python. Entra a http://127.0.0.1:5000 con admin y la contraseña elegida. En siguientes sesiones ejecuta solo la última línea. Para salir usa Ctrl+C. Elimina de .env las dos líneas AZA_ADMIN_* tras comprobar que ya puedes iniciar sesión. El administrador queda en SQLite.

## Demostración
1. La base de demo debe ser nueva. La carga genera 540 registros, tres recetas, tres lotes, seis batches y tres operadores sintéticos. Las imágenes de muestra no representan mediciones industriales. Para ingresar como operador crea una cuenta de prueba o cambia su contraseña en Usuarios. El administrador puede editar el nombre visible manteniendo el login.
2. Abre Resumen y en otra consola ejecuta .web\Scripts\python.exe flujo.py para enviar una imagen por la cola HTTP. Tras cinco segundos comprueba el identificador, la foto y los 10° de R-01. El simulador de Administración genera registros adicionales sin foto y utiliza la misma lógica de persistencia. Para mostrar la vista dual al finalizar, vuelve a ejecutar flujo.py.
3. En Indicadores consulta la curva y las comparaciones. Los datos por operador usan 30 días fijos. El resto responde al rango de fechas. La página 11 del historial acredita acceso más allá de 500 registros.
4. Crea una receta con nombre de versión nuevo, material, espesor en mm, rendimiento porcentual, ideal y límites. Si seleccionas una anterior se desactiva. Termina primero los reenvíos pendientes y actualiza el dispositivo para usar el nombre nuevo. No hay resolución automática de versiones por fecha. Usa un lote con código informativo. En Batches selecciona el lote e ingresa el nombre de receta. El código informativo complementa el identificador interno, no restringe por sí mismo la receta recibida.
5. Para respaldar tu acceso pulsa tu usuario en la cabecera y genera un código de un solo uso válido 90 días. La recuperación invalida sesiones y códigos anteriores. El desafío de suma tras un fallo es básico. La aplicación limita a 30 envíos de login por minuto y origen por proceso. Configura el proxy de confianza antes de exponer a múltiples clientes. Desbloqueo exclusivo para cuentas activas con solo rol operator. Falta segmentar por turno.

## Pruebas
Instala pytest con el Python del entorno y ejecuta python -m pytest -q. Para pruebas HTTP instala requests y locust. No pruebes sobre producción. Con el servidor local activo define DEMO_RECIPE=R-01, DEMO_LOT=L-01, DEMO_BATCH=B-10, DEMO_OPERATOR=operador1, DEMO_USER=admin, DEMO_PASSWORD con la contraseña elegida, DEMO_MARKER con el texto Historial de inspecciones y AZA_CAPTURE_API_KEY con la clave de .env en las variables de entorno. Usa una instalación desechable, porque estas pruebas insertan filas.

    python prueba_local.py
    python -m locust -f locustfile.py --headless -u 20 -r 5 -t 60s --csv carga

La carga emplea sesiones independientes de una misma cuenta de prueba. Consulta evidencias/. Para reproducir el ensayo del archivo original ejecuta python evaluar_base.py RUTA_AL_ARCHIVO_aza. Se lee en modo de solo lectura y se prueba la migración sobre una copia temporal. El archivo original y las credenciales se excluyen del ZIP. Para migrar, usa una copia de la base, imágenes y cola, configura AZA_DATABASE_PATH, AZA_IMAGE_DIR y AZA_CAPTURE_OUTBOX_PATH. No mezcles datos de la demo. Las migraciones se aplican al iniciar. La referencia SQL no contiene usuarios ni datos semilla.

## Operación
Usa la zona America/Santiago en el sistema anfitrión. La hora de inspección se conserva en hora local sin zona por compatibilidad, los eventos en UTC se convierten al mostrar la página. Las horas antiguas ambiguas requieren revisión. Para producción configura secretos externos, un volumen persistente en /data y HTTPS mediante proxy inverso. Dockerfile sirve Waitress en 8080 con cookies seguras. Usa una sola instancia por archivo SQLite y por planificador. Antes de desplegar valida políticas de red, nube y copias. La carpeta .github debe estar en la raíz del repositorio junto a src para CI.

El modo de dispositivos se activa al definir AZA_DEVICE_KEYS como lista JSON no vacía de objetos con id, key y expires (segundos Unix). Se envían X-Device-ID y X-API-Key. Define AZA_DEVICE_ID y AZA_CAPTURE_API_KEY en el equipo emisor. Para rotar añade una clave con expiración, reinicia, prueba el emisor nuevo y retira la antigua. Sin lista se usa la clave única local. No guardar secretos en Git.

Activa respaldos horarios con AZA_BACKUP_DIR en un volumen protegido externo. Sin esa variable el trabajo automático está desactivado. Estas copias no se cifran por sí solas. Controla espacio y rotación en el destino. Para una copia manual y para ensayar una restauración utiliza

    python -m src.respaldo backup ../copias
    python -m src.respaldo restore ../copias/NOMBRE_GENERADO ../restauracion_nueva

La salida restaurada se verifica por hashes, integridad y referencias. Pausa la recepción y la limpieza durante la recuperación. Antes de cambiar rutas revisa imágenes y cola por external_id. Un respaldo de varios archivos en actividad no garantiza una instantánea simultánea. Conserva la versión anterior hasta validar el cambio.

## Laboratorio independiente
En laboratorio/ se encuentran laboratorio.py, medicion.txt, grafico.py y los CSV sintéticos de 50.000 filas. Ejecuta desde esa carpeta con Python 3.12 y matplotlib para regenerar la figura. El laboratorio no altera la base del proyecto.
