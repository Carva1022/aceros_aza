FROM python:3.12-slim
WORKDIR /app
COPY requirements-web.txt .
RUN pip install --no-cache-dir -r requirements-web.txt && useradd -m aza && mkdir /data && chown aza /data
COPY --chown=aza:aza src/ src/
ENV AZA_DATABASE_PATH=/data/aza_trazabilidad.sqlite3 AZA_IMAGE_DIR=/data/images AZA_CAPTURE_OUTBOX_PATH=/data/capture_outbox.sqlite3 COOKIE_SECURE=true TZ=America/Santiago
USER aza
EXPOSE 8080
CMD ["waitress-serve","--listen=0.0.0.0:8080","src.main:app"]
