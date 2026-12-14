# Aceros AZA en Cloudflare D1

Despliegue de **solo la base de datos** del proyecto Aceros AZA en Cloudflare D1
(SQLite gestionado), con el código versionado en GitHub.

## Arquitectura

```
GitHub (aceros_aza)
   │  workflow d1.yml / scripts cloudflare/
   ▼
Cloudflare D1  ──  base "aceros_aza"
   ├── esquema real de sql/schema.sql
   └── datos demo de demo.py (540 inspecciones)
```

No se despliega la aplicación Flask ni Cloudflare Pages. La app local sigue
usando su SQLite; esta base es la demostración de persistencia en la nube.

## Requisitos

- Cuenta de Cloudflare con D1 habilitado.
- Un **API Token** con permisos:
  - `Account` → `D1` → `Edit`
  - `Account` → `Account Settings` → `Read`
- El **Account ID** (visible en la URL del dashboard o en la barra lateral).

## Configuración local

1. Copia `cloudflare/.env.example` a `cloudflare/.env`.
2. Completa:

```
CLOUDFLARE_API_TOKEN=...
CLOUDFLARE_ACCOUNT_ID=...
D1_DATABASE_NAME=aceros_aza
AZA_SEED_ADMIN_PASSWORD=UnaClaveDemoDe12+
```

3. Genera los SQL de siembra (no se suben a Git):

```
python cloudflare/generate_seed.py
```

## Despliegue

```
python cloudflare/deploy_d1.py
```

El script:

1. Busca la base `aceros_aza` o la crea.
2. Importa `cloudflare/schema.d1.sql` si está vacía.
3. Importa `seed_base.sql` (roles, permisos, configuración, admin) y
   `seed_demo.sql` (3 recetas, 3 lotes, 6 batches, 3 operadores, 540 inspecciones).
4. Verifica conteos y escribe `evidencias/d1.txt`.

Verificación sin modificar nada:

```
python cloudflare/deploy_d1.py --verify
```

## Demostración CRUD

```
python cloudflare/crud_demo.py
```

Crea un lote temporal, lo lee, actualiza su producto, lo elimina y comprueba
que no queda ninguna fila. La salida queda en `evidencias/d1_crud.txt`.

Ejemplo equivalente con la API REST de D1:

```
curl -X POST \
  "https://api.cloudflare.com/client/v4/accounts/$CLOUDFLARE_ACCOUNT_ID/d1/database/$D1_ID/query" \
  -H "Authorization: Bearer $CLOUDFLARE_API_TOKEN" \
  -H "Content-Type: application/json" \
  --data '{"sql":"SELECT id,external_id,status FROM inspections ORDER BY id DESC LIMIT 5"}'
```

## GitHub Actions

`.github/workflows/d1.yml` permite:

- **Verificar** la base (manual, `accion=verificar`).
- **Desplegar** esquema y datos demo (manual, `accion=desplegar`, o al cambiar
  `cloudflare/schema.d1.sql` en `main`).
- Ejecutar la **demostración CRUD** y dejar el resultado en el log.

Secretos del repositorio:

| Secreto | Uso |
|---|---|
| `CLOUDFLARE_API_TOKEN` | Autenticación D1 |
| `CLOUDFLARE_ACCOUNT_ID` | Cuenta de Cloudflare |
| `AZA_SEED_ADMIN_PASSWORD` | Contraseña del admin demo |

Variable opcional: `D1_DATABASE_NAME` (por defecto `aceros_aza`).

## Datos demo

| Tabla | Filas |
|---|---|
| `roles` | 3 |
| `permissions` | 11 |
| `users` | 4 (admin + 3 operadores) |
| `recipes` | 3 |
| `lots` | 3 |
| `batches` | 6 |
| `inspections` | 540 |
| `events` | 118 |

Credenciales del administrador: se generan en `cloudflare/credenciales-demo.txt`
(ignorado por Git). **No usar esta base para datos reales.**

## Plan de mantenimiento

| Actividad | Frecuencia | Responsable | Herramienta |
|---|---|---|---|
| Verificar integridad y conteos | Semanal | Responsable de datos | `deploy_d1.py --verify` |
| Aplicar cambios de esquema | Por cambio | Desarrollo | `schema.d1.sql` + PR + workflow |
| Respaldo lógico | Semanal y antes de cada cambio | Responsable de datos | `wrangler d1 export` o API `/export` |
| Restauración de prueba | Mensual | Responsable de datos | Importar el `.sql` en una base D1 nueva |
| Rotación de tokens | Cada 90 días | Seguridad | Dashboard → API Tokens |
| Revisión de cuotas D1 | Mensual | Responsable de datos | Dashboard → D1 → Metrics |
| Limpieza de datos demo | Antes de producción | Desarrollo | `DELETE` por `external_id LIKE 'DEMO-%'` |

### Respaldos

Con Wrangler (si está disponible):

```
wrangler d1 export aceros_aza --remote --output respaldo_aza.sql
```

Sin Node/Wrangler, usar el endpoint `POST /accounts/{account_id}/d1/database/{id}/export`
con el mismo token. Guardar el `.sql` fuera de Git y cifrado.

### Restauración

1. Crear una base D1 nueva (`aceros_aza_restore`).
2. Importar el respaldo con `import_sql` o `wrangler d1 execute --file`.
3. Verificar conteos con `deploy_d1.py --verify` apuntando `D1_DATABASE_NAME` a la base restaurada.
4. Cambiar el nombre solo después de validar.

## Límites y notas

- D1 es SQLite: no soporta `PRAGMA foreign_keys=ON` explícito (las claves
  foráneas se aplican siempre). El esquema se adaptó en `schema.d1.sql`.
- El plan gratuito de D1 tiene límites de filas leídas/escritas y de tamaño;
  revisar métricas antes de cargar datos reales.
- Las imágenes (`image_path`) no se almacenan en D1; solo la ruta de referencia.
- La app Flask no se conecta a D1: usa SQLite local. Para producción habría que
  añadir un Worker o un adaptador HTTP.
