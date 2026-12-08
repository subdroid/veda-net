"""Extract entities and relations from one hymn, using the current ontology.

The model proposes; code checks. Nothing is kept unless it is grounded in the hymn text:
  * an entity's name must be made of words that occur in the hymn (or its title);
  * a relation needs a verbatim supporting quote that occurs in the hymn, and both endpoints
    must be entities that were kept.
Everything dropped is counted, so the extraction report can show how well the ontology fits each text.

The hymn description (from the description agent) is passed as context, to read the verses by: it tells the model who
"thou" is and what the passage is for. It is never evidence: grounding is checked against the verses only.
"""
import os
import re

from pydantic import BaseModel

from agents.hymn_description.agent import render as render_description
from agents.llm import client as llm
from agents.ontology import model as ont

VERIFY_DEFAULT = os.environ.get("VERIFY_RELATIONS", "1") != "0"  # the faithfulness check: precision up, recall down
# Single-word "entities" that are really pronouns: prompts alone do not stop the model from listing them
PRONOUNS = {"thou", "thee", "thy", "thine", "he", "him", "his", "she", "her", "it", "its", "they", "them", "their", "we", "us",
            "our", "you", "ye", "your", "who", "whom", "whose", "this", "that", "these", "those", "i", "me", "my", "mine"}
SEGMENT_CHARS = 4500  # a longer hymn is split at line boundaries and extracted piece by piece


class Ent(BaseModel):
    name: str
    type: str
    proposed_type: str  # used only when type is OTHER: the type you wish existed ("" otherwise)
    description: str


class Rel(BaseModel):
    source: str
    target: str
    type: str
    quote: str


class Extraction(BaseModel):
    entities: list[Ent]
    relations: list[Rel]


SYSTEM = """You extract a knowledge graph from one hymn or passage of an Indic religious text.

Purpose of the graph: {instruction}

Use ONLY these entity types and relation types:
{ontology}

You may be given a short summary of the passage before the verses. It is only context: use it to understand who "thou" or "he" refers to and what the passage is for. Every entity must be NAMED in the verses, and every relation must be supported by words in the verses.

What to extract:
- Entities: the gods, people, beings, places, objects, rituals and ideas NAMED in the verses. Never the passage itself, its title or number, and never a pronoun, adjective or quality ("thou", "mighty"). Give the 5 to 12 that matter most. name = as printed in the verses; description = at most 12 words, from this passage; if no entity type fits, use type OTHER and write in proposed_type the type you wish existed (otherwise proposed_type is "").
- Relations: what one listed entity DOES to, for or with another listed entity, as the verses say (a god slays a demon, a priest offers soma to a god, a seer praises a god). The source does the action, the target receives it. Use the relation types above. quote = a short verbatim piece of the verses (at most 15 words) that says it.
- is_a, member_of, part_of and epithet_of only when the verses say that one named entity is a kind of, a member of, a part of, or another name for another named entity.
- An entity does not need a relation. If the verses do not say what it does or receives, leave it without one. Give at most 12 relations. Never invent."""

# The wording above was chosen by comparing four variants on 16 hymns (with and without the hymn description,
# old and new wording): the description plus this wording doubled the relations that survive the faithfulness
# check (5.6 against 2.8 per hymn) and cut hymns with no relation at all from 6 of 16 to 1 of 16. The old wording
# held the example "Indra is_a Deity" as something to avoid, which primed the model to write exactly that.


class Verdict(BaseModel):
    number: int
    supported: bool


class Verdicts(BaseModel):
    verdicts: list[Verdict]


SYSTEM_VERIFY = """You check relations that were extracted from a passage of an Indic religious text. For each numbered relation, say supported=true ONLY if the quoted words really state that the source has that relation to the target, in that direction. Be strict: if the quote only shows an epithet, an attribute or a loose association, or the direction is reversed, answer false."""

BREVITY = "\n\nIMPORTANT: be very brief. At most 8 entities and 8 relations, descriptions of at most 6 words."


# ---------------------------------------------------------------- grounding helpers


def _words(s: str) -> list[str]:
    return re.findall(r"[^\W\d_]+", s.lower())


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def entity_grounded(name: str, text_words: set[str]) -> bool:
    toks = [w for w in _words(name) if len(w) >= 3]
    return bool(toks) and all(w in text_words for w in toks)


def segments(text: str, max_chars: int = SEGMENT_CHARS) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    segs, cur, size = [], [], 0
    for line in text.split("\n"):
        if size + len(line) + 1 > max_chars and cur:
            segs.append("\n".join(cur))
            cur, size = [], 0
        cur.append(line)
        size += len(line) + 1
    if cur:
        segs.append("\n".join(cur))
    return segs


# ---------------------------------------------------------------- the extraction


def extract_hymn(hymn: dict, onto: ont.Ontology, instruction: str, verify: bool | None = None,
                 description: dict | None = None) -> dict:
    """Extract and ground one hymn. Raises RuntimeError if the LLM fails.

    With verify (default: env VERIFY_RELATIONS, on), a second short call checks that each grounded relation is
    really supported by its quote."""
    verify = VERIFY_DEFAULT if verify is None else verify
    system = SYSTEM.format(instruction=instruction.strip(), ontology=ont.render_for_prompt(onto))
    header = f'{hymn["veda"]}, hymn {hymn["label"]}, titled "{hymn["title"].strip()}"'
    # A description of the hymn (from the description agent) is context for reading it, never evidence
    context = ""
    if description:
        context = ("A summary of this passage, to help you read it (the verses below are the only evidence):\n"
                   f"{render_description(description)}\n\n")

    raw: list[Extraction] = []
    for seg in segments(hymn["text"]):
        human = f"{context}Passage ({header}):\n\n{seg}"
        try:
            raw.append(llm.ask(Extraction, system, human, max_tokens=2500, attempts=1))
        except RuntimeError:  # usually runaway output: try once more, asking for a short answer
            raw.append(llm.ask(Extraction, system + BREVITY, human, max_tokens=1500, attempts=1))

    text_words = set(_words(hymn["text"] + " " + hymn["title"]))
    text_norm = _norm(hymn["text"])
    type_names = {t.name for t in onto.entity_types}
    relation_names = {r.name for r in onto.relation_types}
    rel_by_name = {r.name: r for r in onto.relation_types}

    counts = dict.fromkeys(
        ["entities_proposed", "entities_ungrounded", "entities_pronoun", "entities_other", "relations_proposed",
         "relations_type_assertions", "relations_unsupported", "verify_failed", "relations_bad_type", "relations_dangling", "relations_ungrounded_quote", "relations_range_violation"], 0
    )
    entities: dict[str, dict] = {}
    for part in raw:
        for e in part.entities:
            counts["entities_proposed"] += 1
            name = e.name.strip()
            if not entity_grounded(name, text_words):
                counts["entities_ungrounded"] += 1
                continue
            if all(w in PRONOUNS for w in _words(name)):
                counts["entities_pronoun"] += 1
                counts["entities_ungrounded"] += 1  # dropped like any entity the text does not really name
                continue
            if name.lower() in entities:
                continue
            etype = ont.canon_type(e.type)
            proposed = ""
            if etype not in type_names:  # includes OTHER and types the model made up
                proposed = ont.canon_type(e.proposed_type) or (etype if etype != ont.OTHER else "")
                etype = ont.OTHER
                counts["entities_other"] += 1
            entities[name.lower()] = {
                "name": name, "type": etype, "proposed_type": proposed, "description": e.description.strip()[:200],
            }

    relations, seen = [], set()
    for part in raw:
        for r in part.relations:
            counts["relations_proposed"] += 1
            rtype = ont.canon_relation(r.type)
            # "Indra is_a Deity": an endpoint that is a type name (and not an entity of this hymn) is redundant
            # with the entity's own type
            if any(ont.canon_type(end) in type_names and end.strip().lower() not in entities for end in (r.source, r.target)):
                counts["relations_type_assertions"] += 1
                continue
            if rtype not in relation_names:
                counts["relations_bad_type"] += 1
                continue
            src, dst = entities.get(r.source.strip().lower()), entities.get(r.target.strip().lower())
            if not src or not dst or src is dst:
                counts["relations_dangling"] += 1
                continue
            quote = _norm(r.quote)
            if len(quote) < 8 or quote not in text_norm:
                counts["relations_ungrounded_quote"] += 1
                continue
            key = (src["name"].lower(), rtype, dst["name"].lower())
            if key in seen:
                continue
            seen.add(key)
            rel = rel_by_name[rtype]
            type_ok = ont.is_subtype(onto, src["type"], rel.source_types) and ont.is_subtype(onto, dst["type"], rel.target_types)
            if not type_ok:
                counts["relations_range_violation"] += 1
            relations.append(
                {"source": src["name"], "target": dst["name"], "type": rtype, "quote": r.quote.strip(), "type_ok": type_ok}
            )

    if verify and relations:
        relations = _verify(hymn, relations, rel_by_name, counts)

    return {
        "hymn_id": hymn["hymn_id"],
        "veda": hymn["veda"],
        "label": hymn["label"],
        "title": hymn["title"],
        "entities": list(entities.values()),
        "relations": relations,
        "counts": counts,
    }


def _verify(hymn: dict, relations: list[dict], rel_by_name: dict, counts: dict) -> list[dict]:
    """Faithfulness check: grounding shows the quote exists, this asks whether it says what the relation claims."""
    lines = [
        f'{i}. {r["source"]} --{r["type"]}--> {r["target"]}  [{rel_by_name[r["type"]].definition}]  quote: "{r["quote"]}"'
        for i, r in enumerate(relations, start=1)
    ]
    human = f'Passage title: {hymn["title"].strip()}\n\nRelations:\n' + "\n".join(lines)
    try:
        answer = llm.ask(Verdicts, SYSTEM_VERIFY, human, max_tokens=600, attempts=1)
    except RuntimeError:
        counts["verify_failed"] += 1  # no verdict: keep the relations, they are already grounded
        return relations
    judged = {v.number for v in answer.verdicts}
    supported = {v.number for v in answer.verdicts if v.supported}
    kept = [r for i, r in enumerate(relations, start=1) if i in supported or i not in judged]
    counts["relations_unsupported"] += len(relations) - len(kept)
    return kept
