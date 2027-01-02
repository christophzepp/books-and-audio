FROM node:24-trixie-slim AS mcp
WORKDIR /engine
COPY third_party/arr-mcp/package*.json ./
RUN npm ci --omit=dev --ignore-scripts --no-audit --no-fund

FROM python:3.13-slim-trixie
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends ffmpeg flac libchromaprint1 rsgain tzdata libarchive13t64 && rm -rf /var/lib/apt/lists/*
# Use the same Beets and MediaFile APIs as the isolated tag and library workers.
# Append the tool directory so the main service keeps its own interpreter.
RUN python -m venv /opt/ba-beets \
    && /opt/ba-beets/bin/pip install --no-cache-dir 'beets==2.15.0' 'mediafile==0.18.0' 'pylast>=5,<7' \
    && /opt/ba-beets/bin/python3 -I -c "import beets, pylast; from beets.library import Item, Library; from mediafile import MediaFile; assert beets.__version__ == '2.15.0'"
ENV PATH="${PATH}:/opt/ba-beets/bin"
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py ./
COPY VERSION ./
COPY delivery75/ ./delivery75/
COPY admin_static/ ./admin_static/
COPY lidarr29_engine/ ./lidarr29_engine/
COPY cardcal26_engine/ ./cardcal26_engine/
COPY dav26_engine/ ./dav26_engine/
COPY third_party/ ./third_party/
RUN python originals23.py
RUN python versions25.py --build && chmod 0444 /app/versions25.json
COPY --from=mcp /usr/local/bin/node /usr/local/bin/node
COPY --from=mcp /engine/node_modules ./third_party/arr-mcp/node_modules/
# The CI test tree is mounted read-only at /src, outside the installed Node engine.
# Only the integration tests read this setting.
ENV BA_TEST_ARR=/app/third_party/arr-mcp
RUN echo '{"action":"info"}' | LOG_LEVEL=silent node third_party/arr-mcp/books.mjs | python -c "import json,sys; assert json.load(sys.stdin)==json.load(open('third_party/arr-mcp/surface.json'))"
# Empty named volumes inherit these owners on first use.
RUN install -d -m 0700 -o 1000 -g 1000 /installation /keys /state /state/control /admin-state /admin-state/control
RUN install -d -m 0700 -o 1000 -g 1000 /music-stage /series-write /series-config
RUN chmod 0755 /app/admin_static && chmod 0644 /app/*.py /app/VERSION /app/admin_static/*
USER 1000:1000
CMD ["python", "admin_web.py"]
