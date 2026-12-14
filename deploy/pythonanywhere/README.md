# Despliegue en PythonAnywhere (gratis, sin tarjeta)

Esta guía deja la **app Flask completa** en `https://TUUSUARIO.pythonanywhere.com`
con base SQLite e imágenes en disco persistente (512 MB) y HTTPS automático.

## 1. Crear la cuenta

Entra a <https://www.pythonanywhere.com/registration/register/beginner/>
y crea una cuenta **Beginner** (usuario, email y contraseña; no pide tarjeta).

## 2. Crear la Web app

En el panel:

1. **Web** → **Add a new web app**.
2. **Manual configuration** → **Python 3.12** → **Next** → **Done**.

Esto crea el archivo WSGI que usaremos después.

## 3. Instalar el proyecto

Abre una **consola Bash** (Consoles → Bash) y ejecuta:

```bash
git clone https://github.com/Carva1022/aceros_aza.git
bash ~/aceros_aza/deploy/pythonanywhere/setup.sh TU_USUARIO
```

El script:

- instala `requirements-web.txt` en un virtualenv `.venv`;
- genera `.env` con `FLASK_SECRET_KEY`, `admin` y una contraseña nueva;
- ejecuta `demo.py` (540 inspecciones, 3 recetas, 3 lotes, 6 batches, 3 operadores);
- escribe el WSGI apuntando a `src.main:app`.

## 4. Conectar el virtualenv y recargar

En **Web**:

1. En **Virtualenv**, escribe `/home/TUUSUARIO/aceros_aza/.venv`.
2. Pulsa **Reload**.
3. Abre `https://TUUSUARIO.pythonanywhere.com` e inicia sesión con `admin` y la
   contraseña que imprimió el script.

## Notas y límites del plan gratis

- 512 MB de disco persistente: alcanza para la base y las imágenes de la demo.
- La web gratis debe **renovarse una vez al mes** (botón "Run until 3 months").
- El acceso saliente a Internet está limitado a una lista blanca (GitHub y PyPI
  funcionan; la app no necesita salir a Internet para la demo).
- No hay tareas programadas en cuentas nuevas: el planificador interno de
  APScheduler funciona mientras el worker está vivo, pero la demo no depende de él.
- La demo de Cloudflare D1 (`cloudflare/`) sigue disponible como respaldo.
