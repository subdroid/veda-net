# VANet web app

Small React (Vite) UI for **Veda Agent Net**. It runs separately from the ingest API; the browser only talks HTTP to the ingest webhook on the host.

## Disclaimer

This part was largely generated with Claude. I am familiar with React but not really proficient with it.

## Layout

| Piece | Location | Default URL |
|-------|----------|-------------|
| This app | `web/` (Docker → nginx on port 3000, or `npm run dev`) | `http://localhost:3000` |
| Ingest webhook | `../ingest/server.py` | `http://localhost:8000` |

Configure the ingest base URL at **build time** with `VITE_API_URL`. If unset, the bundle uses `http://localhost:8000` (see `src/App.jsx`). JavaScript runs in the browser, so `localhost` means your machine, not the web container.

## Ingest button design

The ingest flow lives in `src/App.jsx`. The UI is a source dropdown, an **Ingest** button, and a status line (green success / red error).

### What the user does

1. Pick a **source** (today only `vedas`, sent as `{ "source": "vedas" }`).
2. Click **Ingest**.

### What the app does (in order)

1. **Busy state** — Button shows “Sending…”, is disabled, and any previous status is cleared.
2. **Health check (fail fast)** — `GET ${API_URL}/health` with a **2s** timeout (`HEALTH_TIMEOUT_MS`).
   - If there is no timely response, a network error, or any non-OK status (including **404** when the route does not exist yet), the flow stops and the UI shows **`Failed: 500`**.
   - **`POST /ingest` is not called** unless the health check returns OK.

## Graph explorer

The **Graph explorer** tab (`#explorer` in the URL) shows the knowledge graph from Neo4j, through the read-only
`/graph/*` API of the extraction service (`extraction/graph_api.py`, port 8200). It needs the graph database
running and a built graph (Knowledge graph panel on the Pipeline tab).

- **Canvas** (`src/Explorer.jsx`, force-directed): colour = entity type, size = number of hymns it appears in,
  line colour = the text a claim comes from (grey = several texts). Hover a line to see its claims.
- **Overview** shows the strongest claims between the best-known entities. **Search** finds an entity by name or
  spelling variant and **Focus** shows it with its neighbours; **Expand** adds a selected entity's neighbours to the view.
- **Detail panel** lists everything the texts say about the selected entity, grouped by Veda, each claim with its
  quote and source hymn; click the hymn to read its text.
- **Filters**: texts, entity types, one relation, and the size of the overview.
- The Explorer only reads, so it works while an extraction is running. It shows the graph as it was last built.

Dependency: `react-force-graph-2d` (pinned in `package.json`).

## Ontology page

The **Ontology** tab (`#ontology`) shows the ontology the ontology agent built: the entity types as a tree (a type under
another is a kind of it), the relation vocabulary with what each relation connects, the coverage check, what each Veda
proposed, and the descriptions of the sample hymns it was built from. It is read-only: if the ontology is not what you
want, change the agent's prompts and build again from the Pipeline tab. Data comes from `GET /extraction/ontology`.

