# veda-net
 
**A multi-agent system that reads the four Vedas, builds its own ontology, extracts a grounded knowledge graph and answers research questions with hymn-level citations. It runs entirely on a local model.**
 
<!-- Add a screenshot or GIF of the Graph Explorer or Research tab here -->
<!-- ![Graph explorer](docs/explorer.png) -->
 
Example question: *"How do the Rig Veda and the Atharva Veda describe Agni?"* The research agent plans, queries the graph, reads the source hymns to check claims, and answers with every claim tied to a Veda and a hymn.
 
---
 
## Why this exists
 
I wanted to work through, end to end, the engineering problems of building a knowledge graph with LLMs on a real corpus that is hard to work with:
 
- **No ontology exists.** The model has to propose one from the corpus and justify it.
- **Small models hallucinate.** Every entity and relation must be grounded in the verse text.
- **Long runs fail.** Extraction over 2,296 hymns takes hours, so it has to be resumable and stoppable.
- **Answers must be checkable.** The agent may only say what the graph and the source text support.
 
## Architecture
 
```
            ┌────────────────────────── Web app (React) :3000 ──────────────────────────┐
            │  Ingest · Chunk · Ontology · Extraction · Graph Explorer · Research        │
            └───────┬──────────────┬───────────────┬──────────────────────┬─────────────┘
                    ▼              ▼               ▼                      ▼
             ingest :8000    chunking :8100   extraction :8200      research :8300
             PDF → pages     pages → hymns    ontology, extraction,  LangChain deep agent
                                              entity resolution,     + 5 knowledge-graph tools
                                              /graph read API ───────────────┘
                                                     │
                                                     ▼
                                               Neo4j :7474/:7687
 
     All agents ──► vLLM (Qwen3-4B, OpenAI-compatible, tool calling, 32K ctx) :8001 (native on Apple Silicon)
```
 
Every service runs in its own container on a shared Docker network (`vanet-network`). The model server runs natively, because Docker on macOS can't reach the GPU.
 
## Pipeline
 
| Stage | What happens | Where |
|---|---|---|
| **1. Ingest** | PDF → one text record per page | `src/ingest/` |
| **2. Chunk** | An agent finds where each hymn starts and ends | `src/chunking/`, `src/agents/hymn_extraction/` |
| **3. Ontology** | Take a *stratified* sample of hymns per Veda (so the Atharva Veda isn't under-sampled), describe each one, propose types per Veda, merge them into one typed hierarchy, then check coverage | `src/agents/ontology/` |
| **4. Extraction** | For every hymn, write a description (used only as context) and extract entities and relations under the ontology. Each name must appear in the verse, and a second call checks that each relation's quote supports it | `src/agents/entity_extraction/`, `src/extraction/extract_all.py` |
| **5. Knowledge graph** | Resolve entities across hymns and translators (case, diacritics, Keith vs Griffith spellings, plurals). Every claim becomes its own edge carrying Veda, hymn and quote | `src/extraction/resolve.py`, `graph_build.py` |
| **6. Research** | A deep agent with planning, a scratch filesystem and 5 KB tools (`overview`, `search_entities`, `list_entities`, `get_entity`, `read_hymn`) answers from the graph only | `src/research/`, `src/agents/research/` |
 
## Engineering decisions
 
- **Agents are pure.** An agent never reads files or serves HTTP. Services pass it data and store its results, so agents can be tested and reused across services.
- **The model is only a URL.** Agents depend on `LLM_BASE_URL` and `LLM_MODEL`, never on how the model is served, so swapping vLLM for another server changes nothing.
- **Grounding is enforced in code, not just prompts.** `agents/grounding.py` rejects any entity whose name doesn't occur in the text. Pronouns are never entities. Relation quotes are verified by a second call, which you can turn off with `VERIFY_RELATIONS=0` for more recall and less precision.
- **Long jobs are resumable.** Results are appended one hymn at a time, a half-written last line is repaired after a crash, `stop` lets in-flight hymns finish, and hymns are processed round-robin across Vedas so even a partial run is representative.
- **Runs never mix ontologies.** If the ontology or the extraction method changes, old results are moved to `.bak` and the run starts over.
- **Structural rules live in code.** Parents must exist, there are no cycles, sizes are capped, and four relations are always reserved (`is_a`, `member_of`, `part_of`, `epithet_of`).
 
## Quick start
 
**Requirements:** an Apple Silicon Mac, Docker Desktop, Python 3.12, and about 8 GB free for the model.
 
```bash
cd src
 
# 1. Model server (one-time install, then serve)
bash model_serve/install_vllm_metal.sh
bash model_serve/serve_vllm.sh            # Qwen3-4B on :8001
curl localhost:8001/v1/models             # sanity check
 
# 2. Source text: place the translation PDF at
#    src/Four Vedas - English Translation.pdf   (not committed)
 
# 3. Everything else (opens one Terminal tab per service)
bash launch_vanet.sh
```
 
Open **http://localhost:3000** and run the stages in order: Ingest → Chunk → Ontology → Extraction → Knowledge graph → Research.
 
> ⚠️ `launch_vanet.sh` runs `docker system prune -a -f`, which removes **all** unused Docker images and containers on your machine, not just this project's. Remove that line if you don't want that.
 
Or ask the research agent from the API:
 
```bash
curl -X POST localhost:8300/research/ask -H 'content-type: application/json' \
  -d '{"question": "How do the Rig Veda and the Atharva Veda describe Agni?"}'
curl localhost:8300/research/jobs/<job_id>
```
 
You can also query the graph directly in the Neo4j Browser (http://localhost:7474):
 
```cypher
MATCH (i:Entity {name: 'Indra'})-[r]->(x:Entity)
RETURN r.veda AS veda, type(r) AS relation, x.name AS target, r.quote AS quote ORDER BY veda
```
 
## Repository layout
 
```
src/
├── agents/          # all LLM agents, one package each (no I/O, no HTTP)
├── ingest/          # PDF → pages service
├── chunking/        # pages → hymns service
├── extraction/      # ontology + extraction + graph build service, /graph API
├── research/        # research agent service
├── graph/           # Neo4j compose file + useful Cypher
├── model_serve/     # vLLM (vllm-metal) install + serve scripts
├── network/         # shared Docker network
└── web/             # React (Vite) UI
```
 
Each folder has its own README with details.
 
## Results
 
<!-- Fill in from data/Vedas_extraction_report.md once a full run is done -->
| | |
|---|---|
| Hymns processed | 2,296 |
| Entity types in ontology | _TODO_ |
| Entities / relations in graph | _TODO_ / _TODO_ |
| Relations passing the quote check | _TODO_ % |
 
## Known limitations
 
- A 4B model sometimes adds outside knowledge, follows the citation format only partly, or attributes a claim to the wrong entity. Every answer shows its steps so it can be checked.
- Epithets are not yet merged into their god, and one name with two senses (Soma the plant and Soma the god) is one node.
- The research agent handles one question at a time, with no memory between questions and no streaming.
- The launch script is macOS-only.
 
## Stack
Python · FastAPI · LangChain deep agents · vLLM / vllm-metal · Qwen3-4B · Neo4j 5 · Docker Compose · React + Vite
 
The web UI was largely generated with Claude (see `src/web/README.md`). The agents, services and pipeline design are my own.
 
