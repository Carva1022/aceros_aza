"""Crea secretos locales sin sobrescribir una configuración existente."""
import secrets
from getpass import getpass
from pathlib import Path
from dotenv import set_key
if __name__ == '__main__':
    path = Path(__file__).resolve().parent / '.env'
    if path.exists():
        raise SystemExit('Ya existe .env. Se conserva la configuración.')
    password = getpass('Crea la contraseña local para admin (12 caracteres o más): ')
    if len(password)<12 or password!=getpass('Repite la contraseña: ') or '${' in password:
        raise SystemExit('Contraseña corta, incompatible o distinta. Repite la configuración.')
    path.touch(mode=0o600, exist_ok=False)
    for k,v in dict(FLASK_SECRET_KEY=secrets.token_urlsafe(48), AZA_ADMIN_USERNAME='admin',
                    AZA_ADMIN_PASSWORD=password, AZA_CAPTURE_API_KEY=secrets.token_urlsafe(40),
                    AZA_CAPTURE_API_URL='http://127.0.0.1:5000/api/inspections').items():
        set_key(str(path),k,v)
    print('Inicia la aplicación con el usuario admin. No compartas el archivo .env.')
