"""Load the extracted hymns into a Neo4j knowledge graph.

Layers of the graph (every node carries `corpus`, so more corpora can join the same database later):

  source    (:Text {Veda, translator}) -[:HAS_PASSAGE]-> (:Passage {a hymn: title, division, page, text})
  schema    (:EntityType) -[:SUBCLASS_OF]-> (:EntityType)       the taxonomy the ontology agent built
            (:RelationType {definition, allowed source/target types})
  entities  (:Entity:Deity {name, aliases, type, ...}) -[:OF_TYPE]-> (:EntityType)
            (:Passage) -[:MENTIONS {description}]-> (:Entity)
  claims    (:Entity) -[:INVOKES {passage_id, veda, quote}]-> (:Entity)
            one edge per claim, never merged, so "what does each Veda say about X" is a query.
            is_a / member_of / part_of / epithet_of are claims too (instance-level taxonomy).

Rebuilding is safe: it first removes the nodes of the same corpus.
Cypher labels and relationship types cannot be parameters, so they are checked against a strict pattern
before they are put into a query; everything else is passed as a parameter.
"""
import json
import os
import re
import time

import resolve
from agents.ontology import model as ont

NEO4J_URI = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
BROWSER_URL = "http://localhost:7474"

TRANSLATORS = {  # from the cover of the source PDF
    "Rig Veda": "Ralph T.H. Griffith",
    "Yajur Veda": "A.B. Keith",
    "Sama Veda": "Ralph T.H. Griffith",
    "Atharva Veda": "Maurice Bloomfield",
}
_LABEL = re.compile(r"^[A-Za-z][A-Za-z0-9]*$")
_REL = re.compile(r"^[A-Z][A-Z0-9_]*$")


def _batches(rows: list, size: int):
    for i in range(0, len(rows), size):
        yield rows[i : i + size]


def connect(uri: str = NEO4J_URI, wait: int = 90):
    """Open the driver, waiting for the database to come up (it takes a while after `docker compose up`)."""
    from neo4j import GraphDatabase  # imported here so the rest of the package works without the driver

    driver = GraphDatabase.driver(uri, auth=None)
    deadline = time.time() + wait
    while True:
        try:
            driver.verify_connectivity()
            return driver
        except Exception as e:
            if time.time() > deadline:
                raise RuntimeError(f"Neo4j is not reachable at {uri}: {e}") from e
            time.sleep(3)


def _load(path: str) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def build(source: str, data_dir: str, driver=None, on_event=None) -> dict:
    """Resolve entities and load the graph. Returns a summary (also written to <source>_graph_summary.json)."""
    emit = on_event or (lambda e: None)
    ext_path = os.path.join(data_dir, f"{source}_extractions.jsonl")
    if not os.path.exists(ext_path) or os.path.getsize(ext_path) == 0:
        raise FileNotFoundError(f"{source}_extractions.jsonl not found or empty: run the extraction first")
    records = _load(ext_path)
    hymns = _load(os.path.join(data_dir, f"{source}_hymns.jsonl"))
    from extract_all import load_ontology

    onto = load_ontology(data_dir, source)

    emit({"event": "graph_stage", "stage": "Resolving entities across hymns"})
    nodes, edges, stats = resolve.resolve(records, source)

    emit({"event": "graph_stage", "stage": "Connecting to Neo4j"})
    owns_driver = driver is None
    driver = driver or connect()
    try:
        with driver.session() as s:
            summary = _write(s, source, hymns, records, onto, nodes, edges, stats, emit)
    finally:
        if owns_driver:
            driver.close()

    with open(os.path.join(data_dir, f"{source}_graph_summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
    return summary


def _write(s, source: str, hymns, records, onto: ont.Ontology, nodes, edges, stats, emit) -> dict:
    c = {"c": source}
    extracted = {r["hymn_id"] for r in records}

    emit({"event": "graph_stage", "stage": "Clearing the previous graph of this corpus"})
    s.run("MATCH (n {corpus: $c}) DETACH DELETE n", **c).consume()
    for label in ("Text", "Passage", "EntityType", "RelationType", "Entity"):
        s.run(f"CREATE CONSTRAINT {label.lower()}_id IF NOT EXISTS FOR (n:{label}) REQUIRE n.id IS UNIQUE").consume()
    s.run("CREATE INDEX entity_name IF NOT EXISTS FOR (n:Entity) ON (n.name)").consume()

    emit({"event": "graph_stage", "stage": "Loading texts, hymns and the ontology"})
    vedas = sorted({h["veda"] for h in hymns})
    s.run("UNWIND $rows AS r CREATE (:Text {id: r.id, corpus: $c, name: r.name, translator: r.translator})",
          rows=[{"id": f"{source}:{v}", "name": v, "translator": TRANSLATORS.get(v, "")} for v in vedas], **c).consume()
    descriptions = {r["hymn_id"]: r.get("description") or {} for r in records}  # what each hymn is, from the description agent
    passages = [
        {"id": f"{source}:{h['hymn_id']}", "kind": descriptions.get(h["hymn_id"], {}).get("kind", ""),
         "about": descriptions.get(h["hymn_id"], {}).get("about", ""), "purpose": descriptions.get(h["hymn_id"], {}).get("purpose", ""),
         "summary": descriptions.get(h["hymn_id"], {}).get("summary", ""), "text_id": f"{source}:{h['veda']}", "hymn_id": h["hymn_id"], "veda": h["veda"],
         "division": h.get("division") or "", "label": h["label"], "title": h["title"], "page": h["page"],
         "end_page": h.get("end_page", h["page"]), "text": h["text"], "extracted": h["hymn_id"] in extracted}
        for h in hymns
    ]
    for b in _batches(passages, 300):
        s.run("""UNWIND $rows AS r MATCH (t:Text {id: r.text_id})
                 CREATE (t)-[:HAS_PASSAGE]->(:Passage {id: r.id, corpus: $c, hymn_id: r.hymn_id, veda: r.veda,
                   division: r.division, label: r.label, title: r.title, page: r.page, end_page: r.end_page,
                   text: r.text, extracted: r.extracted, kind: r.kind, about: r.about, purpose: r.purpose,
                   summary: r.summary})""", rows=b, **c).consume()

    types = [{"id": f"{source}:{t.name}", "name": t.name, "definition": t.definition, "parent": t.parent and f"{source}:{t.parent}"}
             for t in onto.entity_types]
    types.append({"id": f"{source}:{ont.OTHER}", "name": ont.OTHER, "definition": "no ontology type fits", "parent": None})
    s.run("UNWIND $rows AS r CREATE (:EntityType {id: r.id, corpus: $c, name: r.name, definition: r.definition})", rows=types, **c).consume()
    s.run("""UNWIND $rows AS r WITH r WHERE r.parent IS NOT NULL
             MATCH (a:EntityType {id: r.id}), (b:EntityType {id: r.parent}) CREATE (a)-[:SUBCLASS_OF]->(b)""", rows=types).consume()
    s.run("""UNWIND $rows AS r CREATE (:RelationType {id: r.id, corpus: $c, name: r.name, definition: r.definition,
               source_types: r.src, target_types: r.dst})""",
          rows=[{"id": f"{source}:{r.name}", "name": r.name, "definition": r.definition, "src": r.source_types, "dst": r.target_types}
                for r in onto.relation_types], **c).consume()

    emit({"event": "graph_stage", "stage": f"Loading {len(nodes)} entities"})
    by_label: dict[str | None, list[dict]] = {}
    for n in nodes.values():
        row = {"id": n["id"], "name": n["name"], "type": n["type"], "type_id": f"{source}:{n['type']}", "aliases": n["aliases"],
               "mention_count": n["mention_count"], "hymn_count": n["hymn_count"], "vedas": n["vedas"],
               "type_votes": json.dumps(n["type_votes"])}
        by_label.setdefault(n["type"] if _LABEL.match(n["type"]) else None, []).append(row)
    for label, rows in by_label.items():
        extra = f":{label}" if label else ""
        for b in _batches(rows, 500):
            s.run(f"""UNWIND $rows AS r CREATE (e:Entity{extra} {{id: r.id, corpus: $c, name: r.name, type: r.type,
                        aliases: r.aliases, mention_count: r.mention_count, hymn_count: r.hymn_count,
                        vedas: r.vedas, type_votes: r.type_votes}})""", rows=b, **c).consume()
    for b in _batches([r for rows in by_label.values() for r in rows], 1000):
        s.run("UNWIND $rows AS r MATCH (e:Entity {id: r.id}), (t:EntityType {id: r.type_id}) CREATE (e)-[:OF_TYPE]->(t)", rows=b).consume()

    mentions = [{"p": f"{source}:{m['hymn_id']}", "e": n["id"], "d": m["description"]} for n in nodes.values() for m in n["mentions"]]
    for b in _batches(mentions, 2000):
        s.run("""UNWIND $rows AS r MATCH (p:Passage {id: r.p}), (e:Entity {id: r.e})
                 CREATE (p)-[:MENTIONS {description: r.d, corpus: $c}]->(e)""", rows=b, **c).consume()

    emit({"event": "graph_stage", "stage": f"Loading {len(edges)} claims"})
    by_rel: dict[str, list[dict]] = {}
    skipped = 0
    for e in edges:
        rel = e["type"].upper()
        if not _REL.match(rel):
            skipped += 1
            continue
        by_rel.setdefault(rel, []).append({"a": nodes[e["src"]]["id"], "b": nodes[e["dst"]]["id"], "passage_id": f"{source}:{e['hymn_id']}",
                                           "veda": e["veda"], "quote": e["quote"], "type_ok": e["type_ok"]})
    for rel, rows in by_rel.items():
        for b in _batches(rows, 2000):
            s.run(f"""UNWIND $rows AS r MATCH (a:Entity {{id: r.a}}), (b:Entity {{id: r.b}})
                      CREATE (a)-[:{rel} {{corpus: $c, passage_id: r.passage_id, veda: r.veda, quote: r.quote,
                                           type_ok: r.type_ok}}]->(b)""", rows=b, **c).consume()

    n_claims = sum(len(r) for r in by_rel.values())
    n_entities = s.run("MATCH (e:Entity {corpus: $c}) RETURN count(e) AS n", **c).single()["n"]
    n_claims_db = s.run("MATCH ()-[r]->() WHERE r.corpus = $c AND r.passage_id IS NOT NULL RETURN count(r) AS n", **c).single()["n"]
    return {
        "texts": len(vedas),
        "passages": len(passages),
        "passages_extracted": len(extracted),
        "entity_types": len(types),
        "relation_types": len(onto.relation_types),
        "entities": len(nodes),
        "mentions": len(mentions),
        "claims": n_claims,
        "claims_skipped": skipped,
        "claims_by_type": {k: len(v) for k, v in sorted(by_rel.items(), key=lambda kv: -len(kv[1]))[:12]},
        "merged_nodes": stats["merged_nodes"],
        "cross_veda_entities": stats["cross_veda_nodes"],
        "top_merges": stats["top_merges"],
        "verified": n_entities == len(nodes) and n_claims_db == n_claims,
        "browser": BROWSER_URL,
    }
