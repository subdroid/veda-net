"""Ontology for the knowledge graph: an entity-type taxonomy plus a relation vocabulary.

Two layers live here:
  * schema level   - entity types with parents (Deity < SupernaturalBeing), relation types with
                     allowed source/target types;
  * instance level - four reserved taxonomic relations (is_a, member_of, part_of, epithet_of)
                     that every ontology has and no agent may remove.

The LLM proposes types; this module enforces the invariants (unique names, parents exist, no
cycles, relation endpoints exist, size caps).
"""
import re

from pydantic import BaseModel

MAX_ENTITY_TYPES = 25
MAX_RELATION_TYPES = 24  # four of them are the reserved taxonomic relations
OTHER = "OTHER"  # reserved entity type: "nothing fits"; the extractor says what it wanted instead
ANY = "Any"

# Instance-level taxonomy relations: always present, never merged or dropped
TAXONOMIC = {
    "is_a": "the source is a kind of the target (instance-of or subclass-of)",
    "member_of": "the source belongs to the group or class named by the target",
    "part_of": "the source is a part or component of the target",
    "epithet_of": "the source is another name, title or epithet of the target",
}


class EntityType(BaseModel):
    name: str
    parent: str | None
    definition: str


class RelationType(BaseModel):
    name: str
    definition: str
    source_types: list[str]
    target_types: list[str]


class Ontology(BaseModel):
    version: int = 1
    entity_types: list[EntityType] = []
    relation_types: list[RelationType] = []


# ---------------------------------------------------------------- names


def canon_type(name: str) -> str:
    """'vedic deity' / 'VedicDeity' -> 'VedicDeity'"""
    words = re.findall(r"[A-Za-z0-9]+", name or "")
    return "".join(w[:1].upper() + w[1:] for w in words)


def canon_relation(name: str) -> str:
    """'offers to' / 'OffersTo' -> 'offers_to'"""
    s = re.sub(r"[^A-Za-z0-9]+", "_", (name or "").strip())
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", s)
    return s.lower().strip("_")


# ---------------------------------------------------------------- hierarchy helpers


def ancestors(o: Ontology, name: str) -> list[str]:
    parent = {t.name: t.parent for t in o.entity_types}
    out, seen = [], {name}
    cur = parent.get(name)
    while cur and cur not in seen:
        out.append(cur)
        seen.add(cur)
        cur = parent.get(cur)
    return out


def is_subtype(o: Ontology, name: str, allowed: list[str]) -> bool:
    """Does `name` satisfy a relation endpoint constraint (itself, an ancestor, or Any)?"""
    if not allowed or ANY in allowed:
        return True
    return name in allowed or any(a in allowed for a in ancestors(o, name))


# ---------------------------------------------------------------- invariants


def repair(o: Ontology) -> list[str]:
    """Fix whatever code can fix deterministically. Returns notes on what was changed."""
    notes: list[str] = []

    # entity types: canonical, unique, not reserved
    seen, types = set(), []
    for t in o.entity_types:
        name = canon_type(t.name)
        if not name or name in seen or name in (OTHER, ANY):
            notes.append(f"dropped entity type {t.name!r} (empty, duplicate or reserved)")
            continue
        seen.add(name)
        parent = canon_type(t.parent) if t.parent else ""
        types.append(EntityType(name=name, parent=parent or None, definition=t.definition.strip()))
    o.entity_types = types[:MAX_ENTITY_TYPES]
    if len(types) > MAX_ENTITY_TYPES:
        notes.append(f"cut entity types to {MAX_ENTITY_TYPES}")

    names = {t.name for t in o.entity_types}
    for t in o.entity_types:  # parents must exist
        if t.parent and (t.parent not in names or t.parent == t.name):
            notes.append(f"{t.name}: parent {t.parent!r} not found, made top-level")
            t.parent = None
    notes += _break_cycles(o)  # no cycles

    # relation types: canonical, unique, reserved ones always present
    by_name: dict[str, RelationType] = {}
    for r in o.relation_types:
        name = canon_relation(r.name)
        if not name or name in by_name:
            continue
        by_name[name] = RelationType(
            name=name,
            definition=r.definition.strip(),
            source_types=_endpoints(r.source_types, names),
            target_types=_endpoints(r.target_types, names),
        )
    for name, definition in TAXONOMIC.items():  # reserved relations keep their meaning and stay unconstrained
        by_name[name] = RelationType(name=name, definition=definition, source_types=[ANY], target_types=[ANY])
    custom = [r for n, r in by_name.items() if n not in TAXONOMIC][: MAX_RELATION_TYPES - len(TAXONOMIC)]
    o.relation_types = [by_name[n] for n in TAXONOMIC] + custom
    return notes


def _find_cycle(parent: dict[str, str | None]) -> list[str] | None:
    """The members of one parent cycle (in order), or None. A type is on a cycle if walking up reaches itself again."""
    for start in parent:
        seen, cur = [start], parent.get(start)
        while cur and cur not in seen:
            seen.append(cur)
            cur = parent.get(cur)
        if cur == start:
            return seen
    return None


def _break_cycles(o: Ontology) -> list[str]:
    """Cut every parent cycle. A cycle is cut where the model most likely went wrong: it tends to give the most general
    type a parent by mistake, so the loop is cut at the member with the most other types attached below it."""
    notes = []
    while True:
        parent = {t.name: t.parent for t in o.entity_types}
        cycle = _find_cycle(parent)
        if not cycle:
            return notes
        members = set(cycle)
        attached = dict.fromkeys(cycle, 0)
        for n in parent:  # which loop member does each outside type hang from?
            if n in members:
                continue
            cur, seen = parent[n], {n}
            while cur and cur not in members and cur not in seen:
                seen.add(cur)
                cur = parent.get(cur)
            if cur in members:
                attached[cur] += 1
        top = max(cycle, key=lambda m: attached[m])
        next(t for t in o.entity_types if t.name == top).parent = None
        notes.append(f"{top}: parent cycle ({' > '.join(cycle)}), made top-level")


def _endpoints(types: list[str], known: set[str]) -> list[str]:
    out = []
    for t in types or []:
        c = ANY if t.strip().lower() == "any" else canon_type(t)
        if (c == ANY or c in known) and c not in out:
            out.append(c)
    return out or [ANY]


# ---------------------------------------------------------------- applying proposed changes


def add_types(o: Ontology, entity_types: list[EntityType], relation_types: list[RelationType]) -> list[str]:
    """Add genuinely new types (by canonical name). Existing names are left alone."""
    notes = []
    have = {t.name for t in o.entity_types}
    for t in entity_types:
        name = canon_type(t.name)
        if name and name not in have and name not in (OTHER, ANY):
            o.entity_types.append(t)
            have.add(name)
            notes.append(f"added entity type {name}")
    have_r = {r.name for r in o.relation_types}
    for r in relation_types:
        name = canon_relation(r.name)
        if name and name not in have_r:
            o.relation_types.append(r)
            have_r.add(name)
            notes.append(f"added relation type {name}")
    notes += repair(o)
    return notes


# ---------------------------------------------------------------- rendering


def render_for_prompt(o: Ontology, usage: dict[str, int] | None = None) -> str:
    """Compact text of the ontology for use inside prompts."""
    usage = usage or {}
    lines = ["Entity types (parent in brackets):"]
    for t in o.entity_types:
        used = f" [used {usage[t.name]}x]" if t.name in usage else ""
        parent = f" [{t.parent}]" if t.parent else ""
        lines.append(f"- {t.name}{parent}: {t.definition}{used}")
    if not o.entity_types:
        lines.append("- (none yet)")
    lines.append("Relation types (source types -> target types):")
    for r in o.relation_types:
        used = f" [used {usage[r.name]}x]" if r.name in usage else ""
        lines.append(f"- {r.name} ({'|'.join(r.source_types)} -> {'|'.join(r.target_types)}): {r.definition}{used}")
    return "\n".join(lines)


def tree_text(o: Ontology) -> str:
    """The entity-type taxonomy as an indented tree."""
    children: dict[str | None, list[str]] = {}
    for t in o.entity_types:
        children.setdefault(t.parent, []).append(t.name)
    defs = {t.name: t.definition for t in o.entity_types}
    out: list[str] = []

    def walk(name: str, depth: int) -> None:
        out.append(f"{'  ' * depth}- {name}: {defs[name]}")
        for c in children.get(name, []):
            walk(c, depth + 1)

    for root in children.get(None, []):
        walk(root, 0)
    return "\n".join(out)
