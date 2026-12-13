# RehabNet server image (production mode). Build:  docker build -t rehabnet .
# Run (keys from your secrets manager - never baked into the image or stored next to the data):
#   docker run -p 8000:8000 -v rehabnet-data:/data \
#     -e REHABNET_JWT_SECRET=... -e REHABNET_DATA_KEY=... -e REHABNET_TRUSTED_PROXIES=<your proxy's address> rehabnet
# Put it behind HTTPS (a cloud load balancer / reverse proxy): the camera only works on https:// pages, and the app
# redirects plain HTTP to HTTPS in production. See docs/OPERATIONS.md.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 REHABNET_DATA_DIR=/data REHABNET_ENV=production \
    REHABNET_TRUSTED_PROXIES=127.0.0.1
WORKDIR /srv
COPY requirements-server.txt .
RUN pip install --no-cache-dir -r requirements-server.txt
COPY rehabnet/ rehabnet/
COPY app/__init__.py app/
COPY app/server/ app/server/
COPY app/web/ app/web/
COPY app/data/references/ app/data/references/
COPY tools/backup.py tools/restore.py tools/rotate_key.py tools/create_doctor.py tools/
RUN useradd -m rehabnet && mkdir -p /data && chown rehabnet /data
USER rehabnet
EXPOSE 8000
HEALTHCHECK CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/api/health')"
# X-Forwarded-For is trusted only from REHABNET_TRUSTED_PROXIES (never "*": clients could fake their address and
# dodge the rate limits); no "server: uvicorn" banner; WebSocket messages capped at 64 KB
CMD ["sh", "-c", "exec python -m uvicorn app.server.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips \"$REHABNET_TRUSTED_PROXIES\" --no-server-header --ws-max-size 65536"]
