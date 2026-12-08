FROM python:3.12-slim
WORKDIR /app

# Build context is the repo root (see docker-compose.yml)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY ingest/ ./ingest/
WORKDIR /app/ingest

EXPOSE 8000
CMD ["python", "server.py"]
