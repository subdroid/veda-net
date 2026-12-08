# Agents

All agent code lives here, one package per agent. The services (`chunking/`, `extraction/`, `research/`) are thin
wrappers that run jobs and expose HTTP endpoints; they import these packages. The model server these agents call
is separate: see `model_serve/`.

| Package | Agent | Used by |
|---|---|---|
| `hymn_extraction/` | finds where hymns start and end in the ingested pages | `chunking/` |
| `hymn_description/` | writes a short description of one hymn: what it is, who it is about, what it is for, who takes part. Context for the two agents below, never evidence | `extraction/` |
| `ontology/` | builds the ontology in a single pass from descriptions of a stratified sample, with a coverage check (`agent.py`); `model.py` is the ontology data model and its rules; `instruction.txt` is the purpose it is given | `extraction/` |
| `entity_extraction/` | entities and relations from one hymn's verses, under the ontology, with the description as context; grounding and a faithfulness check | `extraction/` |
| `research/` | a LangChain deep agent that answers questions from the knowledge graph, with its knowledge-graph tools (`kb_tools.py`) | `research/` |
| `llm/` | the shared client the agents use to call the local model | the agents above |
| `grounding.py` | shared check that a name really occurs in a text | `hymn_description`, `entity_extraction` |

## Conventions

- An agent module never reads files or serves HTTP: services hand it data and write its results. Paths, jobs and
  Docker belong to the service.
- Agents are imported as `from agents.<package> import agent`. Entry scripts put the repo root on the path (and the
  Docker images set `PYTHONPATH=/app`), and each image copies only the agents it uses.
- The model is only a URL (`LLM_BASE_URL`, `LLM_MODEL`). Nothing here depends on how it is served.
