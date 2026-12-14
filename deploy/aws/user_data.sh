#!/bin/bash
# Aprovisiona una instancia Ubuntu con Docker y publica Aceros AZA en el puerto 80.
# Los valores __ENTRE_DOBLES_GUIONES_BAJOS__ los reemplaza deploy_ec2.py.
set -euxo pipefail
exec > >(tee -a /var/log/aza-deploy.log) 2>&1

export DEBIAN_FRONTEND=noninteractive
APP_DIR=/opt/aza
DATA_DIR=/opt/aza-data
REPO_URL="__REPO__"
BRANCH="__BRANCH__"

apt-get update -y
apt-get install -y ca-certificates curl git

# Docker oficial
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
chmod a+r /etc/apt/keyrings/docker.asc
. /etc/os-release
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${VERSION_CODENAME} stable" > /etc/apt/sources.list.d/docker.list
apt-get update -y
apt-get install -y docker-ce docker-ce-cli containerd.io
systemctl enable --now docker

# Código
rm -rf "$APP_DIR"
git clone --depth 1 --branch "$BRANCH" "$REPO_URL" "$APP_DIR"
mkdir -p "$DATA_DIR"

# Imagen y contenedor (la base y las imágenes quedan en /opt/aza-data = EBS)
cd "$APP_DIR"
docker build -t aceros-aza:latest .
docker rm -f aza 2>/dev/null || true
docker run -d --name aza --restart unless-stopped \
  -p 80:8080 \
  -v "$DATA_DIR":/data \
  -e FLASK_SECRET_KEY="__SECRET__" \
  -e AZA_ADMIN_USERNAME=admin \
  -e AZA_ADMIN_PASSWORD="__ADMIN_PASS__" \
  -e AZA_CAPTURE_API_KEY="__CAPTURE_KEY__" \
  -e COOKIE_SECURE=false \
  -e TZ=America/Santiago \
  aceros-aza:latest

echo "AZA desplegado en http://$(curl -s http://169.254.169.254/latest/meta-data/public-ipv4)/"
