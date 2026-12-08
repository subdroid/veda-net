# Build context is the repo root (see docker-compose.yml): the image needs the agent code in agents/
FROM python:3.12-slim
WORKDIR /app

COPY extraction/requirements.txt extraction/requirements.txt
RUN pip install --no-cache-dir -r extraction/requirements.txt

# The agents this service uses (the description, ontology (with its instruction) and entity extraction agents, the
# model client and the shared grounding check), then the service. app.py finds data/ next to these folders.
COPY agents/__init__.py agents/grounding.py agents/
COPY agents/llm/__init__.py agents/llm/client.py agents/llm/
COPY agents/hymn_description/ agents/hymn_description/
COPY agents/ontology/ agents/ontology/
COPY agents/entity_extraction/ agents/entity_extraction/
COPY extraction/*.py extraction/

ENV PYTHONPATH=/app
WORKDIR /app/extraction
EXPOSE 8200
CMD ["python", "app.py"]
