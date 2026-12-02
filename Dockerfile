FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DEBIAN_FRONTEND=noninteractive

# Install native FFmpeg + curl for healthchecks
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    curl \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r /app/requirements.txt

COPY backend /app/backend
COPY frontend /app/frontend
COPY config /app/config

RUN mkdir -p /data/recordings /data/snapshots /data/config

ENV VPT_HOST=0.0.0.0 \
    VPT_PORT=8090 \
    VPT_BRIDGE_ENABLED=true \
    VPT_BRIDGE_HOST=127.0.0.1 \
    VPT_BRIDGE_PORT=54455

EXPOSE 8090 54455

CMD ["python", "-m", "backend.main", "--config", "/app/config/settings.ini"]
