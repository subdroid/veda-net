# Veda research agent

A [LangChain deep agent](https://docs.langchain.com/oss/python/deepagents/overview) that answers questions
about the Vedas by searching the knowledge graph. Ask it in the web app (**Research** tab) or through the API.

```
web app :3000 ──► research :8300 (deep agent) ──tools──► extraction :8200 /graph API ──► Neo4j
                                   └────────────► vLLM (Qwen3-4B, tool calling) on the host :8001
```

## Run

1. vLLM must be started with tool calling and a long context. `bash model_serve/serve_vllm.sh` does both
   (an older server started without `--enable-auto-tool-choice` rejects tool calls: restart it).
2. The graph database and the extraction service must be up, and a graph built.
3. `cd research && docker compose up --build`, or use `launch_vanet.sh`.

```bash
curl -X POST localhost:8300/research/ask -H 'content-type: application/json' \
  -d '{"question": "How do the Rig Veda and the Atharva Veda describe Agni?"}'
curl localhost:8300/research/jobs/<job_id>      # steps so far, then the answer
```

## What the agent has

- `create_deep_agent` brings planning (a to-do list), a scratch filesystem and sub-agents.
- Five knowledge-base tools (`kb_tools.py`): `knowledge_base_overview`, `search_entities`, `list_entities`
  (all entities of a type, such as every Seer), `get_entity` (claims grouped by Veda, with quotes and source
  hymns) and `read_hymn` (the text, to check a claim). They return short plain text, not JSON.
- A system prompt (`agent.py`) that makes it answer only from what the tools return, say when the knowledge base
  has nothing, keep each claim with the entity it belongs to, and cite Veda and hymn.

Env: `LLM_BASE_URL`, `LLM_MODEL`, `GRAPH_API`, `RESEARCH_PLANNING` (to-do tool), `RESEARCH_THINKING`
(Qwen3 reasons first: slower, leaks `<think>` text that the service strips).

## Known limits of this first version

- A 4B model sometimes adds remarks from its own knowledge, follows the citation format only partly, and
  can attribute a claim to the wrong entity. Each answer shows its steps so it can be checked.
- The knowledge base only covers the hymns extracted so far.
- One question at a time, no memory between questions, no streaming of the answer text.
