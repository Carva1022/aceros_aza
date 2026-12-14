# Despliegue en AWS Academy (EC2 + Docker)

Este despliegue publica la **aplicación Flask completa** (no solo la base de datos) en una
instancia EC2 del laboratorio de AWS Academy, con disco EBS persistente para la base SQLite
y las imágenes de inspección.

## Qué crea

- Instancia `t3.micro` (o `t2.micro`) con Ubuntu 22.04.
- Security group con los puertos `80` (app) y `22` (administración).
- Docker instalado por `user-data`.
- Contenedor `aceros-aza` escuchando en el puerto 80.
- Volumen persistente en `/opt/aza-data` (base `aza_trazabilidad.sqlite3` + `images/`).

La primera vez, el contenedor ejecuta `demo.py` y siembra 540 inspecciones de prueba.

## Requisitos

1. Iniciar el laboratorio en **AWS Academy → Learner Lab → Start Lab** (círculo verde).
2. Copiar las credenciales de **AWS Details → AWS CLI**.
3. Tener `boto3` instalado (`python -m pip install boto3`).

## Ejecución

```powershell
$env:AWS_ACCESS_KEY_ID="..."
$env:AWS_SECRET_ACCESS_KEY="..."
$env:AWS_SESSION_TOKEN="..."
python deploy/aws/deploy_ec2.py
```

También puedes guardar las tres variables en `deploy/aws/aws.env` (ignorado por Git).

Al terminar imprime la URL pública, el usuario `admin` y una contraseña generada.
El resumen queda en `deploy/aws/instance.json` (ignorado por Git).

## Notas

- La instalación y compilación demora 3-5 minutos; revisa `http://IP/` hasta que responda.
- El laboratorio de AWS Academy tiene **tiempo limitado**: mantén la sesión activa durante la
  exposición y detén los recursos al finalizar para no consumir créditos.
- Para HTTPS real se puede añadir Caddy con un dominio `nip.io` delante del contenedor.
- La demo de Cloudflare D1 (`cloudflare/`) sigue disponible como respaldo de la base de datos.
