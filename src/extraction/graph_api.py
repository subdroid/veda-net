"""Read-only API over the knowledge graph, for the web app's Explorer. Mounted by app.py under /graph.

Everything is a parameterised Cypher query; nothing from the request is ever pasted into a query.
Entities are returned as nodes, and all claims between the same two entities are collapsed into one
link that lists them, so a pair that three Vedas talk about is one line with three claims on it.
"""
from collections import defaultdict

from fastapi import APIRouter, HTTPException, Query

import graph_build

router = APIRouter(prefix="/graph", tags=["graph"])

CLAIM = "r.passage_id IS NOT NULL"  # claim edges carry the hymn they came from; structural edges do not
NODE_FIELDS = "e.id AS id, e.name AS name, e.type AS type, e.aliases AS aliases, e.mention_count AS mentions, e.hymn_count AS hymns, e.vedas AS vedas"

_driver = None


def _run(query: str, **params) -> list[dict]:
    global _driver
    try:
        if _driver is None:
            _driver = graph_build.connect(wait=5)
        with _driver.session() as s:
            return [r.data() for r in s.run(query, **params)]
    except RuntimeError as e:  # connect() failed: the database is not up
        _driver = None
        raise HTTPException(status_code=503, detail=str(e)) from e
    except Exception as e:
        _driver = None  # a dropped connection should not be reused
        raise HTTPException(status_code=503, detail=f"Graph query failed: {e}") from e


def _csv(value: str) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()]


def _links(ids: list[str], corpus: str, vedas: list[str], relation: str) -> list[dict]:
    """Claims between the given entities, collapsed per (source, target) pair."""
    rows = _run(
        f"""MATCH (a:Entity {{corpus: $c}})-[r]->(b:Entity {{corpus: $c}})
            WHERE a.id IN $ids AND b.id IN $ids AND {CLAIM}
              AND ($relation = '' OR type(r) = $relation) AND (size($vedas) = 0 OR r.veda IN $vedas)
            RETURN a.id AS source, b.id AS target, type(r) AS relation, r.veda AS veda, r.quote AS quote""",
        c=corpus, ids=ids, vedas=vedas, relation=relation,
    )
    pairs: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for r in rows:
        pairs[(r["source"], r["target"])].append({"relation": r["relation"], "veda": r["veda"], "quote": r["quote"]})
    return [
        {"source": s, "target": t, "claims": claims[:25], "count": len(claims), "vedas": sorted({c["veda"] for c in claims})}
        for (s, t), claims in pairs.items()
    ]


def _nodes(ids: list[str], corpus: str) -> list[dict]:
    return _run(f"MATCH (e:Entity {{corpus: $c}}) WHERE e.id IN $ids RETURN {NODE_FIELDS}", c=corpus, ids=ids)


@router.get("/meta")
def meta(source: str = "Vedas") -> dict:
    """What the graph contains: totals, entity types, relation types and Vedas (for filters and legend)."""
    c = {"c": source}
    totals = _run(
        """MATCH (e:Entity {corpus: $c}) WITH count(e) AS entities
           OPTIONAL MATCH (p:Passage {corpus: $c, extracted: true}) WITH entities, count(p) AS hymns
           OPTIONAL MATCH ()-[r]->() WHERE r.corpus = $c AND r.passage_id IS NOT NULL
           RETURN entities, hymns, count(r) AS claims""", **c)[0]
    return {
        "source": source,
        **totals,
        "entity_types": _run("MATCH (e:Entity {corpus: $c}) RETURN e.type AS name, count(*) AS count ORDER BY count DESC", **c),
        "relation_types": _run(
            "MATCH ()-[r]->() WHERE r.corpus = $c AND r.passage_id IS NOT NULL RETURN type(r) AS name, count(*) AS count ORDER BY count DESC", **c),
        "vedas": _run("MATCH (t:Text {corpus: $c}) RETURN t.name AS name, t.translator AS translator ORDER BY name", **c),
    }


@router.get("/search")
def search(q: str = Query(..., min_length=1, max_length=80), source: str = "Vedas", limit: int = Query(12, ge=1, le=50)) -> dict:
    """Entities whose name or any alias contains the text, best-known first."""
    needle = q.strip().lower()
    rows = _run(
        f"""MATCH (e:Entity {{corpus: $c}})
            WHERE toLower(e.name) CONTAINS $q OR any(a IN e.aliases WHERE toLower(a) CONTAINS $q)
            RETURN {NODE_FIELDS} ORDER BY e.hymn_count DESC, e.mention_count DESC LIMIT $limit""",
        c=source, q=needle, limit=limit)
    return {"results": rows}


@router.get("/entities")
def entities(type: str, source: str = "Vedas", limit: int = Query(30, ge=1, le=100)) -> dict:
    """Entities of one type or of any sub-type of it (Seer, Deity...), best-known first."""
    rows = _run(
        f"""MATCH (t:EntityType {{corpus: $c}}) WHERE toLower(t.name) = toLower($type)
            MATCH (x:EntityType {{corpus: $c}})-[:SUBCLASS_OF*0..]->(t)
            MATCH (e:Entity {{corpus: $c}})-[:OF_TYPE]->(x)
            RETURN DISTINCT {NODE_FIELDS} ORDER BY hymns DESC, mentions DESC LIMIT $limit""",
        c=source, type=type.strip(), limit=limit)
    return {"results": rows}


@router.get("/overview")
def overview(source: str = "Vedas", limit: int = Query(80, ge=5, le=400), vedas: str = "", types: str = "", relation: str = "") -> dict:
    """A readable starting view: the claims between the best-known entities, with their endpoints.

    Picking entities by fame alone would mostly show unconnected dots (few entities have claims
    with each other), so entities are chosen through their claims: every entity shown has at least one.
    If the filters leave no claims at all, it falls back to the best-known entities themselves."""
    v, t = _csv(vedas), _csv(types)
    pairs = _run(
        f"""MATCH (e:Entity {{corpus: $c}})-[r]->(b:Entity {{corpus: $c}})
            WHERE {CLAIM} AND ($relation = '' OR type(r) = $relation) AND (size($vedas) = 0 OR r.veda IN $vedas)
              AND (size($types) = 0 OR (e.type IN $types AND b.type IN $types))
            WITH e, b, count(r) AS n
            RETURN e.id AS src, b.id AS dst ORDER BY e.hymn_count + b.hymn_count DESC, n DESC LIMIT 1500""",
        c=source, vedas=v, types=t, relation=relation)
    chosen: list[str] = []
    for p in pairs:
        new = [x for x in dict.fromkeys((p["src"], p["dst"])) if x not in chosen]
        if len(chosen) + len(new) <= limit:
            chosen += new
    if chosen:
        nodes = _nodes(chosen, source)
    else:
        nodes = _run(
            f"""MATCH (e:Entity {{corpus: $c}})
                WHERE (size($types) = 0 OR e.type IN $types) AND (size($vedas) = 0 OR any(x IN e.vedas WHERE x IN $vedas))
                RETURN {NODE_FIELDS} ORDER BY e.hymn_count DESC, e.mention_count DESC LIMIT $limit""",
            c=source, types=t, vedas=v, limit=limit)
    ids = [n["id"] for n in nodes]
    return {"nodes": nodes, "links": _links(ids, source, v, relation)}


@router.get("/neighborhood")
def neighborhood(id: str, source: str = "Vedas", limit: int = Query(60, ge=1, le=300), vedas: str = "", relation: str = "") -> dict:
    """An entity, the entities it has claims with (either direction) and the claims among all of them."""
    v = _csv(vedas)
    near = _run(
        f"""MATCH (a:Entity {{id: $id, corpus: $c}})-[r]-(b:Entity {{corpus: $c}})
            WHERE {CLAIM} AND ($relation = '' OR type(r) = $relation) AND (size($vedas) = 0 OR r.veda IN $vedas)
            WITH b, count(r) AS n ORDER BY n DESC LIMIT $limit RETURN b.id AS id""",
        id=id, c=source, vedas=v, relation=relation, limit=limit)
    ids = [id] + [r["id"] for r in near if r["id"] != id]
    nodes = _nodes(ids, source)
    if not any(n["id"] == id for n in nodes):
        raise HTTPException(status_code=404, detail=f"No entity {id!r}")
    return {"center": id, "nodes": nodes, "links": _links(ids, source, v, relation)}


@router.get("/entity")
def entity(id: str, source: str = "Vedas") -> dict:
    """Everything known about one entity: its type chain, every claim with its source, and where it is mentioned."""
    found = _nodes([id], source)
    if not found:
        raise HTTPException(status_code=404, detail=f"No entity {id!r}")
    chain = _run(
        """MATCH (:Entity {id: $id, corpus: $c})-[:OF_TYPE]->(t:EntityType)
           OPTIONAL MATCH p = (t)-[:SUBCLASS_OF*0..]->(a:EntityType)
           RETURN a.name AS name ORDER BY length(p)""", id=id, c=source)
    claims = _run(
        f"""MATCH (e:Entity {{id: $id, corpus: $c}})-[r]->(o:Entity)
            WHERE {CLAIM} RETURN 'out' AS direction, type(r) AS relation, o.id AS other_id, o.name AS other, o.type AS other_type,
                                 r.veda AS veda, r.quote AS quote, r.passage_id AS passage_id
            UNION ALL
            MATCH (e:Entity {{id: $id, corpus: $c}})<-[r]-(o:Entity)
            WHERE {CLAIM} RETURN 'in' AS direction, type(r) AS relation, o.id AS other_id, o.name AS other, o.type AS other_type,
                                 r.veda AS veda, r.quote AS quote, r.passage_id AS passage_id""",
        id=id, c=source)
    mentions = _run(
        """MATCH (p:Passage)-[m:MENTIONS]->(:Entity {id: $id, corpus: $c})
           RETURN p.id AS passage_id, p.veda AS veda, p.label AS label, p.title AS title, p.division AS division,
                  p.page AS page, m.description AS description ORDER BY p.veda, p.page""", id=id, c=source)
    titles = {m["passage_id"]: m for m in mentions}
    missing = [c["passage_id"] for c in claims if c["passage_id"] not in titles]
    if missing:
        for p in _run("MATCH (p:Passage) WHERE p.id IN $ids RETURN p.id AS passage_id, p.veda AS veda, p.label AS label, p.title AS title",
                      ids=list(set(missing))):
            titles[p["passage_id"]] = p
    for c in claims:
        p = titles.get(c["passage_id"], {})
        c["hymn"] = f"{p.get('label', '')} {p.get('title', '')}".strip()
    return {"entity": found[0], "type_chain": [r["name"] for r in chain], "claims": claims, "mentions": mentions}


@router.get("/passage")
def passage(id: str) -> dict:
    """One hymn with its text, so a claim can be checked against its source."""
    rows = _run("MATCH (p:Passage {id: $id}) RETURN p.id AS id, p.veda AS veda, p.division AS division, p.label AS label, "
                "p.title AS title, p.page AS page, p.text AS text, p.kind AS kind, p.about AS about, p.purpose AS purpose, "
                "p.summary AS summary", id=id)
    if not rows:
        raise HTTPException(status_code=404, detail=f"No passage {id!r}")
    return rows[0]
