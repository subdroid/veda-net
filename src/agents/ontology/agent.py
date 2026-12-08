"""The ontology agent: builds the ontology in a single pass from short descriptions of sampled hymns.

No pilot extraction, no metrics, no refinement loop: the ontology is a hypothesis that you read (the web app has an
Ontology page), and if you do not like it you change the prompts below and build again. What stays are two cheap
guards that need no judgement loop:
  * the structural rules of ontology/model.py (parents exist, no cycles, size caps, the reserved relations);
  * a coverage check: every kind of thing the purpose names (gods, seers, rituals...) must have a type; one targeted
    attempt adds what is missing.

Steps:  1. per Veda, propose types from that Veda's descriptions (the Vedas differ: hymns of praise, ritual prose, charms);
        2. merge the proposals into one ontology with a type hierarchy;
        3. coverage check, with one fill step if something is missing.
"""
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from pydantic import BaseModel

from agents.hymn_description.agent import render as render_description
from agents.llm import client as llm
from agents.ontology import model as ont

MAX_ENTITY_TYPES_PER_VEDA = 12
MAX_RELATION_TYPES_PER_VEDA = 10
MAX_FILL = 5


class Proposal(BaseModel):
    entity_types: list[ont.EntityType]
    relation_types: list[ont.RelationType]


class Categories(BaseModel):
    categories: list[str]


class Cover(BaseModel):
    category: str
    type: str | None  # the ontology entity type that represents the category, or null if none does


class Coverage(BaseModel):
    items: list[Cover]


# What a good ontology looks like here. These lessons came from earlier runs: types that describe rituals instead of
# kinds of things, gods filed together with people, qualities as types, and relation names that contain a noun.
RULES = """- Entity types are KINDS OF THINGS named in the passages: a god, a sage, a priest, a tribe, a river, an animal, a \
sacrificial object or offering, a ritual, a place, a mythical being, a group of gods, an abstract concept.
- People are never a kind of god: seers, priests, kings, tribes and clans belong under a Person type (or at the top \
level), never under Deity. Places and rivers, animals and plants have their own types.
- Qualities, epithets and pronouns are not types ("mighty", "thou"). Do not make types about the passage itself \
(Hymn, Text, Purpose, Context) and none whose name ends in Type, Form or Context.
- Do not make several types for one idea (a Ritual family: RitualAction, RitualObject, RitualContext...). A catch-all \
type that swallows many different things is a sign that a real type is missing.
- Entity type: singular PascalCase noun. "parent" is a more general type from the same ontology, or null for a top-level \
class. One-sentence definition.
- Relation type: a snake_case VERB (praises, offers_to, slays, composed_by) with a direction: the source does it to \
the target; the definition must say so ("The source praises the target"). Never put a thing's name inside a relation \
name (no invokes_horse): use the plain verb. source_types and target_types are entity type names, or Any.
- Give each relation ONE direction, in the active voice. Never add the inverse (praises AND is_praised_by, invokes AND \
is_invoked_by) and never two relations that mean the same (invokes, calls_upon): keep the plainest verb.
- No vague relations: is_related_to, is_connected_to, is_associated_with, mentions and similar say nothing, so leave \
them out. Each relation must name a specific action or fact (praises, offers_to, slays, composed_by, dwells_in).
- Keep source_types and target_types BROAD: use a general parent type (Person, Object, Entity) or Any rather than a \
short list of narrow types, because a relation whose types are too narrow rejects true statements. A relation takes \
at most 3 types on each side.
- The relations is_a, member_of, part_of and epithet_of already exist. Do not propose them."""

SYSTEM_PROPOSE = """You design part of an ontology for a knowledge graph of Indic religious texts.

Purpose of the graph: {instruction}

You see short descriptions of {n} passages from the {veda}: what each is, who it is about, what it is for, and who takes \
part in it. Propose the entity types and relation types needed to represent passages like these. At most \
{max_entities} entity types and {max_relations} relation types.

{rules}"""

SYSTEM_MERGE = """You merge draft ontologies for a knowledge graph of Indic religious texts into ONE ontology.

Purpose of the graph: {instruction}

You are given one draft per text (the Rig Veda, Yajur Veda, Sama Veda and Atharva Veda differ: hymns of praise, ritual \
prose, charms). Produce a single ontology:
- At most {max_entities} entity types and {max_relations} relation types. Merge synonyms and near-duplicates, and keep the \
types that matter for the purpose of the graph.
- Build a hierarchy: general types at the top level, specific ones under them with "parent". Keep it shallow. A parent is
always MORE general than its child (Sage under Person, never Person under Sage). The few most general types have a null
parent: never make the most general type a child of a more specific one.
- Keep types general enough to serve other texts too (the graph will later also hold the Mahabharata and Ramayana).
- Make sure every kind of thing the purpose names has its own type.
- Relations: combine the drafts' relations into one short vocabulary of specific active verbs. Drop inverses, \
synonyms and vague relations, and widen narrow source and target types to their common parent.

{rules}"""

SYSTEM_FILL = """You add missing entity types to an ontology for a knowledge graph of Indic religious texts.

Purpose of the graph: {instruction}

These kinds of things are named in the purpose but no entity type represents them: {gaps}.
Add one entity type for each (at most {max_fill} in total), with a more general parent from the ontology below if one \
fits. Add relation types only if they are clearly needed.

{rules}"""

SYSTEM_CATEGORIES = """List the kinds of concrete THINGS (beings, people, objects, places, practices) that the purpose below \
says the knowledge graph must capture, as short plural nouns. At most 5.
Example: for "Capture warriors, castles and battles, and what each chronicle says about them" the answer is ["warriors", \
"castles", "battles"].
Do NOT list texts, sources, claims, types, hierarchies, comparisons or other abstract goals.

Purpose: {instruction}"""

SYSTEM_COVERAGE = """You check an ontology against a list of categories. For each category, give the name of the ontology \
entity type that represents it (a type or one of its sub-types), or null if no type represents it. Use only type names \
from the ontology; do not invent names."""

# Words that describe the graph itself, not things in the texts: never a category to cover
META_WORDS = {"type", "types", "hierarchy", "hierarchies", "claim", "claims", "source", "sources", "text", "texts",
              "period", "periods", "agent", "agents", "comparison", "comparisons", "kind", "kinds", "graph"}


# ---------------------------------------------------------------- the three steps


def _render_items(items: list[dict]) -> str:
    """Descriptions as compact lines for a prompt. items: [{label, title, description}]."""
    return "\n".join(f"[{i['label']} {i['title']}]\n{render_description(i['description'])}\n" for i in items)


def _render_proposal(veda: str, p: Proposal) -> str:
    lines = [f"Draft from the {veda}:", "Entity types:"]
    lines += [f"- {t.name}" + (f" (parent {t.parent})" if t.parent else "") + f": {t.definition}" for t in p.entity_types]
    lines.append("Relation types:")
    lines += [f"- {r.name} ({'|'.join(r.source_types)} -> {'|'.join(r.target_types)}): {r.definition}" for r in p.relation_types]
    return "\n".join(lines)


def propose(veda: str, items: list[dict], instruction: str) -> Proposal:
    system = SYSTEM_PROPOSE.format(
        instruction=instruction.strip(), n=len(items), veda=veda, rules=RULES,
        max_entities=MAX_ENTITY_TYPES_PER_VEDA, max_relations=MAX_RELATION_TYPES_PER_VEDA,
    )
    return llm.ask(Proposal, system, f"Descriptions of passages from the {veda}:\n\n{_render_items(items)}", max_tokens=2500)


def merge(drafts: dict[str, Proposal], instruction: str) -> Proposal:
    system = SYSTEM_MERGE.format(instruction=instruction.strip(), rules=RULES,
                                 max_entities=ont.MAX_ENTITY_TYPES, max_relations=ont.MAX_RELATION_TYPES - len(ont.TAXONOMIC))
    human = "\n\n".join(_render_proposal(v, p) for v, p in drafts.items())
    return llm.ask(Proposal, system, human, max_tokens=3500)


def purpose_categories(instruction: str) -> list[str]:
    """The kinds of things the purpose names (gods, seers, rituals, ...)."""
    out = llm.ask(Categories, SYSTEM_CATEGORIES.format(instruction=instruction.strip()), "List the categories.", max_tokens=400)
    return [c.strip() for c in out.categories if c.strip() and c.strip().lower() not in META_WORDS][:5]


def coverage_gaps(onto: ont.Ontology, categories: list[str]) -> list[str]:
    """Categories that no ontology type represents. The model answers, code verifies that the type exists."""
    if not categories:
        return []
    names = {t.name for t in onto.entity_types}
    human = ont.render_for_prompt(onto).split("Relation types")[0] + "\nCategories: " + ", ".join(categories)
    try:
        answer = llm.ask(Coverage, SYSTEM_COVERAGE, human, max_tokens=600)
    except RuntimeError:
        return []  # no audit possible: do not block the build on it
    covered = {c.category.strip().lower() for c in answer.items if c.type and ont.canon_type(c.type) in names}
    return [c for c in categories if c.lower() not in covered]


def fill_gaps(onto: ont.Ontology, gaps: list[str], instruction: str) -> list[str]:
    """One targeted attempt to add the missing types. Returns what changed."""
    system = SYSTEM_FILL.format(instruction=instruction.strip(), gaps=", ".join(gaps), max_fill=MAX_FILL, rules=RULES)
    add = llm.ask(Proposal, system, ont.render_for_prompt(onto), max_tokens=1500)
    return ont.add_types(onto, add.entity_types[:MAX_FILL], add.relation_types[:MAX_FILL])


# ---------------------------------------------------------------- the whole build


def build(by_veda: dict[str, list[dict]], instruction: str, emit: Callable[[dict], None]) -> tuple[ont.Ontology, dict]:
    """Build the ontology from described hymns, {veda: [{hymn_id, label, title, description}]}.

    Returns (ontology, build info). Raises RuntimeError if no Veda could be proposed at all."""
    info: dict = {"method": "single pass from hymn descriptions", "merge": "model", "failed_vedas": []}

    emit({"event": "induce_stage", "stage": f"Proposing types from the descriptions of {len(by_veda)} texts"})

    def work(veda: str):
        try:
            return veda, propose(veda, by_veda[veda], instruction), None
        except RuntimeError as e:  # one text failing must not end the build
            return veda, None, str(e)

    with ThreadPoolExecutor(max_workers=len(by_veda) or 1) as pool:
        outcomes = list(pool.map(work, by_veda))
    drafts = {v: p for v, p, err in outcomes if p is not None}
    info["failed_vedas"] = [{"veda": v, "error": err} for v, p, err in outcomes if p is None]
    if not drafts:
        raise RuntimeError(f"No proposals could be made: {info['failed_vedas'][0]['error']}")
    info["drafts"] = {v: {"entity_types": [t.name for t in p.entity_types], "relation_types": [r.name for r in p.relation_types]}
                      for v, p in drafts.items()}

    emit({"event": "induce_stage", "stage": "Merging the proposals into one ontology"})
    onto = ont.Ontology(version=1)
    ont.repair(onto)
    try:
        merged = merge(drafts, instruction)
        ont.add_types(onto, merged.entity_types, merged.relation_types)
    except RuntimeError:  # the merge failed: fall back to the union of the drafts, still a valid ontology
        info["merge"] = "union of the drafts (the merge call failed)"
        for p in drafts.values():
            ont.add_types(onto, p.entity_types, p.relation_types)

    emit({"event": "induce_stage", "stage": "Checking that the purpose is covered"})
    info["categories"] = purpose_categories(instruction)
    gaps = coverage_gaps(onto, info["categories"])
    info["gaps_before"] = gaps
    if gaps:
        try:
            fill_gaps(onto, gaps, instruction)
        except RuntimeError:
            pass
        gaps = coverage_gaps(onto, info["categories"])
    info["gaps_after"] = gaps
    ont.repair(onto)
    return onto, info
