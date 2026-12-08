# Build context is the repo root (see docker-compose.yml): the image needs the agent code in agents/
FROM python:3.12-slim
WORKDIR /app

COPY chunking/requirements.txt chunking/requirements.txt
RUN pip install --no-cache-dir -r chunking/requirements.txt

# The one agent this service uses, then the service. pipeline.py finds data/ next to these folders.
COPY agents/__init__.py agents/__init__.py
COPY agents/hymn_extraction/ agents/hymn_extraction/
COPY chunking/*.py chunking/

ENV PYTHONPATH=/app
WORKDIR /app/chunking
EXPOSE 8100
CMD ["python", "app.py"]
