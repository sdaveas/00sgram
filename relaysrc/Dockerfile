# Reconstructed 2026-12-06 from the running Pi image (the original Dockerfile
# was not on disk). Same base, same files, same CMD.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
RUN mkdir -p /data

CMD ["python", "-m", "app.relayd"]
