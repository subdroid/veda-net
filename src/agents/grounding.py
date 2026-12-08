"""Small helpers shared by the agents to check that a name really occurs in a text."""
import re


def words(s: str) -> list[str]:
    return re.findall(r"[^\W\d_]+", s.lower())


def name_grounded(name: str, text_words: set[str]) -> bool:
    """True if every significant word (3+ letters) of the name occurs in the text."""
    toks = [w for w in words(name) if len(w) >= 3]
    return bool(toks) and all(w in text_words for w in toks)
