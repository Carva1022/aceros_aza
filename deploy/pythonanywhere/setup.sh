#!/bin/bash
# Instala Aceros AZA en una cuenta de PythonAnywhere (plan Beginner).
#
# Uso, en una consola Bash de PythonAnywhere:
#   git clone https://github.com/Carva1022/aceros_aza.git
#   bash ~/aceros_aza/deploy/pythonanywhere/setup.sh TU_USUARIO
#
# Antes de ejecutarlo crea la Web app en:
#   Web -> Add a new web app -> Manual configuration -> Python 3.12 -> Next -> Done
set -euo pipefail

USERNAME="${1:-}"
if [ -z "$USERNAME" ]; then
  echo "Uso: bash deploy/pythonanywhere/setup.sh TU_USUARIO"
  exit 1
fi

APP_DIR="$HOME/aceros_aza"
REPO="https://github.com/Carva1022/aceros_aza.git"

cd "$HOME"
if [ -d "$APP_DIR/.git" ]; then
  cd "$APP_DIR"
  git pull --ff-only || true
else
  git clone "$REPO" "$APP_DIR"
  cd "$APP_DIR"
fi

PY=""
for candidate in python3.12 python3.11 python3.10 python3; do
  if command -v "$candidate" >/dev/null 2>&1; then PY="$candidate"; break; fi
done
echo "Usando $PY"

if [ ! -d .venv ]; then
  "$PY" -m venv .venv
fi
.venv/bin/python -m pip install --upgrade pip >/dev/null
.venv/bin/pip install -r requirements-web.txt

if [ ! -f .env ]; then
  SECRET=$(.venv/bin/python -c "import secrets;print(secrets.token_urlsafe(48))")
  PASS=$(.venv/bin/python -c "import secrets;print(secrets.token_urlsafe(18))")
  cat > .env <<ENV
FLASK_SECRET_KEY=$SECRET
AZA_ADMIN_USERNAME=admin
AZA_ADMIN_PASSWORD=$PASS
COOKIE_SECURE=true
TZ=America/Santiago
ENV
  echo "Se creó .env con una contraseña nueva."
fi

mkdir -p data
if [ ! -f data/aza_trazabilidad.sqlite3 ]; then
  .venv/bin/python demo.py
fi

WSGI="/var/www/${USERNAME}_pythonanywhere_com_wsgi.py"
if [ -d /var/www ]; then
  cat > "$WSGI" <<WSGIEOF
import os
import sys

path = os.path.expanduser('~/aceros_aza')
if path not in sys.path:
    sys.path.insert(0, path)
os.chdir(path)

from src.main import app as application
WSGIEOF
  echo "WSGI escrito en $WSGI"
else
  echo "ATENCIÓN: no existe /var/www. Crea primero la Web app (Manual configuration) y vuelve a ejecutar."
fi

echo "---------------------------------------------"
echo "Usuario: admin"
grep AZA_ADMIN_PASSWORD .env || true
echo "URL: https://${USERNAME}.pythonanywhere.com"
echo "Recuerda: Web -> Virtualenv = /home/${USERNAME}/aceros_aza/.venv"
echo "Luego pulsa Reload."
