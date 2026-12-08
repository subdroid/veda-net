"""The hymn description agent: a short, plain description of one hymn.

Vedic hymns are mostly praise, petition and ritual formula, not statements of fact, so "what is this passage,
who is it about, what is it for" is the honest summary. The description is CONTEXT: the ontology agent builds
its types from descriptions, and the extraction agent uses one to understand who "thou" is. It is never
evidence: relations are still grounded in the verses. The only code check is on the participants: each named
participant must really occur in the hymn.
"""
from pydantic import BaseModel

from agents.grounding import name_grounded, words
from agents.llm import client as llm

DESCRIBE_CHARS = 5000  # a longer hymn is described from its first part


class Participant(BaseModel):
    name: str
    what_it_is: str


class Description(BaseModel):
    kind: str
    about: str
    purpose: str
    summary: str
    participants: list[Participant]


SYSTEM = """You describe one passage (a hymn, prayer, charm or ritual formula) from an English translation of the \
{veda}, for a reader who has not seen it.

- kind: what sort of passage it is, in a few words ("hymn of praise", "charm against fever", "formula for an offering").
- about: who or what it is addressed to or concerned with, as named in the passage ("Agni", "fever"). Empty if unclear.
- purpose: what the speaker wants, or what the passage is used for, as the passage shows ("to ask for wealth").
- summary: at most two sentences saying what is said or asked.
- participants: up to 8 named gods, people, beings, places or objects in the passage. For each, name exactly as \
printed, and what_it_is: a few words on what kind of thing it is HERE ("god addressed", "sage", "plant used in the \
rite", "offering").

Use ONLY the passage. Do not add anything you know about the gods or the Vedas from elsewhere. Be brief."""

BREVITY = "\n\nIMPORTANT: be very brief. Summary of one short sentence, at most 4 participants."


def describe_hymn(hymn: dict) -> dict:
    """Describe one hymn. Returns {kind, about, purpose, summary, participants}. Raises RuntimeError if the LLM fails."""
    system = SYSTEM.format(veda=hymn["veda"])
    header = f'{hymn["veda"]}, hymn {hymn["label"]}, titled "{hymn["title"].strip()}"'
    human = f"Passage ({header}):\n\n{hymn['text'][:DESCRIBE_CHARS]}"
    try:
        out = llm.ask(Description, system, human, max_tokens=700, attempts=1)
    except RuntimeError:  # usually runaway output: try once more, asking for a short answer
        out = llm.ask(Description, system + BREVITY, human, max_tokens=400, attempts=1)

    text_words = set(words(hymn["text"] + " " + hymn["title"]))
    kept = [p for p in out.participants if name_grounded(p.name, text_words)]
    return {
        "kind": out.kind.strip(),
        "about": out.about.strip(),
        "purpose": out.purpose.strip(),
        "summary": out.summary.strip(),
        "participants": [{"name": p.name.strip(), "what_it_is": p.what_it_is.strip()} for p in kept[:8]],
    }


def render(d: dict, with_participants: bool = True) -> str:
    """The description as a few plain lines, for use inside another agent's prompt."""
    lines = [f"What it is: {d['kind']}"]
    if d.get("about"):
        lines.append(f"About / addressed to: {d['about']}")
    if d.get("purpose"):
        lines.append(f"Purpose: {d['purpose']}")
    if d.get("summary"):
        lines.append(f"Summary: {d['summary']}")
    if with_participants and d.get("participants"):
        lines.append("Taking part: " + "; ".join(f"{p['name']} ({p['what_it_is']})" for p in d["participants"]))
    return "\n".join(lines)
