FROM python:3.12-slim
WORKDIR /app
COPY requirements-web.txt .
RUN pip install --no-cache-dir -r requirements-web.txt \
    && useradd -m aza \
    && mkdir -p /data \
    && chown aza /data
COPY --chown=aza:aza src/ src/
COPY --chown=aza:aza demo.py ./
COPY --chown=aza:aza test_images/ test_images/
ENV AZA_DATABASE_PATH=/data/aza_trazabilidad.sqlite3 \
    AZA_IMAGE_DIR=/data/images \
    AZA_CAPTURE_OUTBOX_PATH=/data/capture_outbox.sqlite3 \
    COOKIE_SECURE=true \
    TZ=America/Santiago
USER aza
EXPOSE 8080
CMD ["sh", "-c", "if [ ! -f \"$AZA_DATABASE_PATH\" ]; then python demo.py; fi; exec waitress-serve --listen=0.0.0.0:8080 src.main:app"]
