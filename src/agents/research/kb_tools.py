"""Tools that let the research agent search the knowledge graph.

They call the read-only /graph API of the extraction service (which owns the Neo4j connection), so the
agent never writes Cypher. Every tool returns SHORT plain text: a small local model reads these results
inside its context window, so raw JSON dumps would drown it. A failing call returns a message, not an exception,
so the agent can say that the knowledge base is unavailable instead of crashing.
"""
import os

import httpx
from langchain_core.tools import tool

GRAPH_API = os.environ.get("GRAPH_API", "http://localhost:8200")
SOURCE = "Vedas"
CLAIMS_PER_VEDA = 6
QUOTE_CHARS = 120


def _get(path: str, **params) -> dict | str:
    """GET /graph/<path>. Returns the JSON, or a plain-text error message."""
    try:
        r = httpx.get(f"{GRAPH_API}/graph/{path}", params={"source": SOURCE, **params}, timeout=30)
    except httpx.HTTPError as e:
        return f"The knowledge base is not reachable ({e.__class__.__name__}). Tell the user it is unavailable."
    if r.status_code == 404:
        return "Not found in the knowledge base."
    if r.status_code != 200:
        detail = r.json().get("detail", r.text) if r.headers.get("content-type", "").startswith("application/json") else r.text
        return f"The knowledge base returned an error: {str(detail)[:200]}"
    return r.json()


def _resolve(entity: str) -> tuple[str | None, str]:
    """Accept an entity id ('Vedas:agni') or a name ('Agni'). Returns (id, note); id is None if nothing matches."""
    entity = entity.strip()
    if entity.startswith(f"{SOURCE}:"):
        return entity, ""
    found = _get("search", q=entity, limit=5)
    if isinstance(found, str):
        return None, found
    results = found["results"]
    if not results:
        return None, f"No entity matching '{entity}' in the knowledge base."
    exact = [r for r in results if r["name"].lower() == entity.lower()]
    best = exact[0] if exact else results[0]
    others = [r["name"] for r in results if r["id"] != best["id"]]
    note = f"(Using '{best['name']}'; other matches: {', '.join(others)}.)\n" if others and not exact else ""
    return best["id"], note


@tool
def knowledge_base_overview() -> str:
    """Describe what the knowledge base contains: how many hymns of the four Vedas it covers, the kinds of
    entities and relations it knows. Call this first when you need to know how much evidence is available."""
    m = _get("meta")
    if isinstance(m, str):
        return m
    types = ", ".join(f"{t['name']} ({t['count']})" for t in m["entity_types"][:10])
    rels = ", ".join(f"{r['name'].lower().replace('_', ' ')} ({r['count']})" for r in m["relation_types"][:10])
    vedas = ", ".join(f"{v['name']} (translated by {v['translator']})" for v in m["vedas"])
    return (
        f"The knowledge base was built from {m['hymns']} extracted hymns of the Vedas ({vedas}). "
        f"It holds {m['entities']} entities and {m['claims']} claims. Only the extracted hymns are covered, "
        f"so the absence of something is not proof that the texts do not say it.\n"
        f"Entity types: {types}.\nRelations: {rels}."
    )


@tool
def search_entities(query: str) -> str:
    """Find entities (gods, seers, rituals, offerings, places...) by name. Matches spelling variants too.
    Use it to check how an entity is named in the knowledge base before asking for its details."""
    found = _get("search", q=query, limit=8)
    if isinstance(found, str):
        return found
    if not found["results"]:
        return (f"No entity named '{query}' in the knowledge base. (Note for you, not for the user: if '{query}' is a name, "
                f"the knowledge base has nothing on it. If it is a KIND of thing such as seers or offerings, call "
                f"list_entities with the type instead, and keep working on any other part of the question.)")
    return "\n".join(
        f"- {r['name']} [{r['type']}], id {r['id']}, in {r['hymns']} hymns of: {', '.join(r['vedas'])}"
        for r in found["results"]
    )


@tool
def list_entities(entity_type: str, limit: int = 15) -> str:
    """List the entities of one type (for example Seer, Deity, SacrificialOffering, Plant), best-known first.
    Use it for questions about a whole kind of thing, such as "which seers are mentioned?".
    knowledge_base_overview shows which types exist."""
    found = _get("entities", type=entity_type, limit=max(1, min(int(limit), 40)))
    if isinstance(found, str):
        return found
    if not found["results"]:
        return f"No entities of type '{entity_type}'. knowledge_base_overview lists the types that exist."
    return "\n".join(
        f"- {r['name']} [{r['type']}], id {r['id']}, in {r['hymns']} hymns of: {', '.join(r['vedas'])}"
        for r in found["results"]
    )


@tool
def get_entity(entity: str) -> str:
    """Get everything the knowledge base says about one entity, given its name or id: its type, which Vedas
    mention it, and its claims grouped by Veda. Each claim shows who does what to whom, a quote from the text
    and the source hymn (with a passage id you can pass to read_hymn). Use it to compare what different Vedas say."""
    entity_id, note = _resolve(entity)
    if entity_id is None:
        return note
    d = _get("entity", id=entity_id)
    if isinstance(d, str):
        return d
    e = d["entity"]
    by_veda: dict[str, list[dict]] = {}
    for c in d["claims"]:
        by_veda.setdefault(c["veda"], []).append(c)
    mention_by_veda: dict[str, int] = {}
    for m in d["mentions"]:
        mention_by_veda[m["veda"]] = mention_by_veda.get(m["veda"], 0) + 1

    lines = [
        f"{note}{e['name']} [{' > '.join(d['type_chain']) or e['type']}], id {e['id']}.",
        "Mentioned in: " + ", ".join(f"{v} ({n} hymn{'s' if n != 1 else ''})" for v, n in sorted(mention_by_veda.items())) + ".",
    ]
    if e.get("aliases"):
        lines.append(f"Also written: {', '.join(e['aliases'])}.")
    if not d["claims"]:
        lines.append("No claims about it have been extracted yet.")
    for veda, claims in sorted(by_veda.items()):
        lines.append(f"{veda}:")
        for c in claims[:CLAIMS_PER_VEDA]:
            rel = c["relation"].lower().replace("_", " ")
            who = f"{e['name']} {rel} {c['other']}" if c["direction"] == "out" else f"{c['other']} {rel} {e['name']}"
            quote = c["quote"][:QUOTE_CHARS] + ("..." if len(c["quote"]) > QUOTE_CHARS else "")
            lines.append(f'  - {who}. "{quote}" (hymn {c["hymn"] or "?"}, passage id {c["passage_id"]})')
        if len(claims) > CLAIMS_PER_VEDA:
            lines.append(f"  ... and {len(claims) - CLAIMS_PER_VEDA} more claims in the {veda}.")
    return "\n".join(lines)


@tool
def read_hymn(passage_id: str, max_chars: int = 1500) -> str:
    """Read the text of one hymn by its passage id (as shown by get_entity). Use it to check a claim against
    the source, or to quote the actual words. The text is shortened to max_chars."""
    passage_id = passage_id.strip()
    if not passage_id.startswith(f"{SOURCE}:"):  # models often drop the "Vedas:" prefix
        passage_id = f"{SOURCE}:{passage_id}"
    p = _get("passage", id=passage_id)
    if isinstance(p, str):
        return p
    max_chars = max(200, min(int(max_chars), 4000))
    text = p["text"]
    cut = text[:max_chars] + ("\n[... shortened]" if len(text) > max_chars else "")
    return f"{p['veda']}, {p['label']} {p['title']} ({p['division']}, page {p['page']}):\n{cut}"


KB_TOOLS = [knowledge_base_overview, search_entities, list_entities, get_entity, read_hymn]
