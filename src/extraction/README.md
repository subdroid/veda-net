# Extraction: ontology, extraction, knowledge graph

Three long jobs, started from the web app (or the API) and run one at a time by the service on :8200:

1. **Ontology** (a few minutes): a stratified sample of hymns is described, and the ontology agent builds the ontology
   from those descriptions in a single pass. See below.
2. **Extraction** (hours, resumable, stoppable): every hymn is described, then the extraction agent reads its verses
   with that description as context and extracts entities and relations under the ontology.
3. **Knowledge graph** (minutes): entities are resolved across hymns and loaded into Neo4j. Needs `graph/`.

Order: Ingest, Chunk, Ontology, Extraction, Knowledge graph. The agents themselves are in `agents/`; this folder is
the service around them (jobs, files, HTTP).

## Run

vLLM must be serving (`bash model_serve/serve_vllm.sh`) and the hymns must exist (`data/Vedas_hymns.jsonl`,
produced by Ingest then Chunk).

```bash
.venv/bin/python extraction/run.py                  # build the ontology from 50 described hymns
.venv/bin/python extraction/run.py --sample 12      # a quick try
```

Install once: `.venv/bin/pip install -r extraction/requirements.txt`.

## The ontology build (`run.py`, `agents/ontology/`)

1. **Sample**: a fixed share of hymns from each Veda (Rig 35%, Yajur 25%, Sama 15%, Atharva 25%), spread across divisions.
   Purely random sampling would give the Atharva Veda, whose charms look nothing like the other texts, about 4 of 50.
2. **Describe**: the description agent (`agents/hymn_description/`) writes a short description of each sampled hymn: what it
   is, who it is about, what it is for, who takes part. Descriptions are kept in `data/Vedas_descriptions.jsonl`.
3. **Propose, merge, check**: the ontology agent proposes types per Veda from that Veda's descriptions, merges the proposals
   into one ontology with a type hierarchy, then runs a coverage check: every kind of thing the instruction names (gods,
   seers, rituals...) must have a type, with one targeted attempt to add what is missing.

There is no pilot extraction, no scoring and no refinement loop. The ontology is a hypothesis: read it on the **Ontology**
page of the web app, and if you do not like it, change the prompts in `agents/ontology/agent.py` (or the instruction in
`agents/ontology/instruction.txt`) and build again. Four relations are reserved in every ontology and cannot be removed:
`is_a`, `member_of`, `part_of`, `epithet_of`. The structural rules (parents exist, no cycles, size caps) are enforced
by code. The previous ontology is kept as `Vedas_ontology.prev.json`.

| file (in `data/`) | content |
|---|---|
| `Vedas_ontology.json` | the ontology, with how it was built (sample ids, coverage check, what each text proposed) |
| `Vedas_descriptions.jsonl` | a description per hymn |
| `Vedas_ontology_report.md` | readable summary |

`GET /extraction/ontology` serves the same for the web app.

## Extraction over all hymns (`extract_all.py`)

- `POST /extraction/run {"source": "Vedas", "limit": 24}` (`limit` is optional, for a trial run).
- Each hymn goes through two agents: the **description agent** (reused from `Vedas_descriptions.jsonl` if the hymn was
  already described) and the **extraction agent**, which reads the verses with the description as context. The description
  helps it understand who "thou" is and what the passage is for; it is never evidence: entities and quotes are still checked
  against the verses. Each record keeps its description, and the graph stores it on the hymn.
- Each finished hymn is appended to `data/Vedas_extractions.jsonl` at once, so a rerun resumes where it
  stopped; a half-written last line after a crash is repaired. `POST /extraction/stop` lets the hymns in
  flight finish, then ends cleanly.
- Hymns are taken round-robin across the four Vedas, so even a partial run is representative.
- If the ontology or the extraction method changed since the last run, the old results are kept as `.bak` and the run
  starts over (mixing two ontologies in one graph would be meaningless).
- A second short call checks that each relation's quote really supports it (`VERIFY_RELATIONS=0` turns it off:
  more relations, lower precision). Pronouns are never entities.
- `data/Vedas_extraction_report.md` gives quality per Veda: a high OTHER rate means the ontology (built from
  a small sample) fits that Veda badly. Expect several hours for all 2,296 hymns on this machine (the description step
  adds to the extraction itself).

## Knowledge graph (`resolve.py`, `graph_build.py`, `graph_api.py`)

- `POST /extraction/graph {"source": "Vedas"}`. Entities with the same normalised name become one node
  (case, diacritics, Keith's c-cedilla vs Griffith's s, hyphens and plurals ignored); every claim stays its own
  edge with the hymn, Veda and quote, so "what does each Veda say about X" is a query. See [graph/README.md](../graph/README.md).
- Rebuilding is safe: it removes the previous graph of the same corpus first.
- Not done yet: merging epithets into their god, and one name with two senses (Soma the plant and the god) is one node.

- `graph_api.py` serves read-only queries under `/graph` (`meta`, `search`, `overview`, `neighborhood`, `entity`, `passage`)
  for the web app's Graph explorer. They do not use the one-job lock, so the Explorer works during a long extraction.

## Files

`app.py` (service), `run.py` (ontology job), `extract_all.py` (full run), `resolve.py`, `graph_build.py`, `graph_api.py`.
