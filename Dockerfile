# spooldog: the site in one image. Mount your model folder at /models and keep /data.
FROM python:3.13-slim-trixie

# libarchive reads zip, 7z and rar packs; the link gives it one path on every architecture
RUN apt-get update \
 && apt-get install -y --no-install-recommends libarchive13t64 \
 && rm -rf /var/lib/apt/lists/* \
 && ln -s "$(find /usr/lib -name 'libarchive.so.13' | head -n 1)" /usr/local/lib/libarchive.so.13

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt && rm /tmp/requirements.txt

COPY app/ /app/
# the guide, so Help can show its pages inside the site
COPY docs/ /docs/

# /data: queue, collections, print photos, settings (keep). /cache: thumbnails and meshes (safe to delete).
# Both are open to any user so the container can run as whoever owns your files (--user).
RUN mkdir -p /models /data /cache && chmod 1777 /data /cache

ARG VERSION=dev
ENV SPOOLDOG_VERSION=$VERSION \
    LIBARCHIVE=/usr/local/lib/libarchive.so.13 \
    PRINTS_ROOT=/models \
    PRINTS_DATA=/data \
    PRINTS_CACHE=/cache \
    PRINTS_PORT=8080 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

VOLUME ["/data", "/cache"]
EXPOSE 8080
HEALTHCHECK --interval=60s --timeout=10s --retries=3 \
  CMD ["python3", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/manifest.webmanifest', timeout=5)"]

USER 1000:1000
CMD ["python3", "-s", "/app/server.py"]
