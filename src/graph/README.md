# Knowledge graph database (Neo4j)

A single Neo4j Community container on `vanet-network`. The extraction service loads the graph into it
(**Knowledge graph** panel in the web app).

```bash
docker compose up -d      # start (Browser at http://localhost:7474, no login)
docker compose down       # stop, data kept
docker compose down -v    # stop and wipe the graph
```

The database has no password: it is published on 127.0.0.1 only, for local development.

## Useful Cypher (paste into the Browser)

What does each Veda say about Indra?

```cypher
MATCH (i:Entity {name: 'Indra'})-[r]->(x:Entity)
RETURN r.veda AS veda, type(r) AS relation, x.name AS target, r.quote AS quote ORDER BY veda
```

Entities that appear in more than one Veda:

```cypher
MATCH (e:Entity) WHERE size(e.vedas) > 1 RETURN e.name, e.type, e.vedas, e.hymn_count ORDER BY e.hymn_count DESC LIMIT 25
```

The type taxonomy:

```cypher
MATCH (a:EntityType)-[:SUBCLASS_OF]->(b:EntityType) RETURN a, b
```
