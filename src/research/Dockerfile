# Build context is the repo root (see docker-compose.yml): the image needs the agent code in agents/
FROM python:3.12-slim
WORKDIR /app

COPY research/requirements.txt research/requirements.txt
RUN pip install --no-cache-dir -r research/requirements.txt

COPY agents/__init__.py agents/__init__.py
COPY agents/research/ agents/research/
COPY research/*.py research/

ENV PYTHONPATH=/app
WORKDIR /app/research
EXPOSE 8300
CMD ["python", "app.py"]
