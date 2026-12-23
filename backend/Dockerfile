FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

# Logos, dish photos and uploaded menus live in a volume mounted here
ENV UPLOAD_DIR=/data/uploads
RUN useradd -m appuser && mkdir -p /data/uploads && chown -R appuser /data
USER appuser

EXPOSE 8000
# Single worker: the WebSocket hub is in-memory (see app/realtime.py)
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips=*"]
