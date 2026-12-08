"""Entity resolution: merge the per-hymn mentions of one name into one node, keep every claim.

Deliberately simple and deterministic (no LLM): two mentions are the same entity when their
normalised names are equal. Normalisation removes what differs between translators and hymns:
case, diacritics, Keith's c-cedilla (the sibilant that Griffith writes "s"), hyphens and dashes,
a leading "the" and a plural "s" ("Maruts", "Vrtras").

Known limits, for later: no merging of epithets into their god (the extractor already records
`epithet_of` edges for that), and one name with two senses ("Soma" the plant and the god) is one node
whose `type_votes` shows the disagreement.
"""
import re
import unicodedata
from collections import Counter

from agents.ontology import model as ont


def norm_name(name: str) -> str:
    s = name.strip().lower().replace("ç", "s")
    s = "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    tokens = s.split()
    if tokens and tokens[0] == "the" and len(tokens) > 1:
        tokens = tokens[1:]
    if tokens:
        last = tokens[-1]
        if len(last) > 4 and last.endswith("s") and not last.endswith(("ss", "us", "is")):
            tokens[-1] = last[:-1]
    return " ".join(tokens)


def resolve(records: list[dict], corpus: str) -> tuple[dict[str, dict], list[dict], dict]:
    """Returns (nodes by key, edges, stats). A node: id, name, type, aliases, mentions, ...
    An edge is one claim: src/dst node keys, relation type, and where it was said (hymn, Veda, quote)."""
    acc: dict[str, dict] = {}
    local: dict[tuple[str, str], str] = {}  # (hymn_id, surface name lower) -> node key
    n_mentions = 0
    for rec in records:
        for e in rec["entities"]:
            key = norm_name(e["name"])
            if not key:
                continue
            n_mentions += 1
            a = acc.setdefault(key, {"surface": Counter(), "types": Counter(), "mentions": []})
            a["surface"][e["name"]] += 1
            a["types"][e["type"]] += 1
            a["mentions"].append({"hymn_id": rec["hymn_id"], "veda": rec["veda"], "description": e["description"]})
            local[(rec["hymn_id"], e["name"].lower())] = key

    nodes: dict[str, dict] = {}
    for key, a in acc.items():
        votes = dict(a["types"])
        typed = {t: c for t, c in votes.items() if t != ont.OTHER}
        name = sorted(a["surface"].items(), key=lambda kv: (-kv[1], len(kv[0])))[0][0]
        nodes[key] = {
            "id": f"{corpus}:{key.replace(' ', '-')}",
            "key": key,
            "name": name,
            "type": max(typed, key=typed.get) if typed else ont.OTHER,
            "type_votes": votes,
            "aliases": sorted(set(a["surface"]) - {name}),
            "mention_count": len(a["mentions"]),
            "hymn_count": len({m["hymn_id"] for m in a["mentions"]}),
            "vedas": sorted({m["veda"] for m in a["mentions"]}),
            "mentions": a["mentions"],
        }

    edges, seen = [], set()
    for rec in records:
        for r in rec["relations"]:
            s = local.get((rec["hymn_id"], r["source"].lower()))
            d = local.get((rec["hymn_id"], r["target"].lower()))
            if not s or not d or s == d:
                continue
            k = (s, r["type"], d, rec["hymn_id"])
            if k in seen:
                continue
            seen.add(k)
            edges.append({"src": s, "dst": d, "type": r["type"], "hymn_id": rec["hymn_id"], "veda": rec["veda"],
                          "quote": r["quote"], "type_ok": r.get("type_ok", True)})

    merged = sorted((n for n in nodes.values() if n["aliases"]), key=lambda n: -n["mention_count"])
    stats = {
        "entity_mentions": n_mentions,
        "nodes": len(nodes),
        "claims": len(edges),
        "merged_nodes": len(merged),
        "cross_veda_nodes": sum(1 for n in nodes.values() if len(n["vedas"]) > 1),
        "top_merges": [{"name": n["name"], "aliases": n["aliases"][:6], "mentions": n["mention_count"]} for n in merged[:10]],
    }
    return nodes, edges, stats
