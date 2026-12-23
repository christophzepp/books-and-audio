FROM python:3.13-slim-trixie
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN apt-get update && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends ffmpeg tzdata beets && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py ./
COPY VERSION ./
COPY admin_static/ ./admin_static/
# Empty named volumes inherit these owners on first use.
RUN install -d -m 0700 -o 1000 -g 1000 /installation /keys /state /state/control /admin-state /admin-state/control
RUN install -d -m 0700 -o 1000 -g 1000 /music-stage /series-write /series-config
RUN chmod 0755 /app/admin_static && chmod 0644 /app/*.py /app/VERSION /app/admin_static/*
USER 1000:1000
CMD ["python", "admin_web.py"]
