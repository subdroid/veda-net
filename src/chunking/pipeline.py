"""Pages → hymns → chunks. See README.md for the overview."""
import json
import os

from agents.hymn_extraction import agent as veda_hymn_agent

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT, "data")

# Web app `source` value → pages file from ingest (matched case-insensitively in data/)
SOURCES = {"Vedas": "vedas_pages.jsonl"}


def _pages_path(source: str) -> str | None:
    want = SOURCES[source].lower()
    if not os.path.isdir(DATA_DIR):
        return None
    for name in os.listdir(DATA_DIR):
        if name.lower() == want:
            return os.path.join(DATA_DIR, name)
    return None


def load_pages(source: str) -> list[dict]:
    path = _pages_path(source)
    if path is None:
        raise FileNotFoundError(f"{SOURCES[source]} not found in {DATA_DIR}; run Ingest first")
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f]


class ExtractionFailed(RuntimeError):
    """Every LLM window failed (e.g. vLLM is down). Raised before anything is written."""


def write_jsonl(path: str, rows: list[dict]) -> None:
    # Write to a temp file, then rename: a crash mid-write cannot leave a half-written file
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def extract_hymns(pages: list[dict], max_pages: int | None = None, on_progress=None) -> tuple[list[dict], dict]:
    """Step 1: LLM + rules → list of hymn dicts, plus agent stats. on_progress(done, total) counts LLM windows."""
    return veda_hymn_agent.run(pages, max_pages, on_progress)


def make_chunks(hymns: list[dict]) -> list[dict]:
    """Step 2 (stub): one placeholder chunk per hymn until real chunking exists."""
    return [
        {
            "chunk_id": f"{h['hymn_id']}-c1",
            "hymn_id": h["hymn_id"],
            "title": h["title"],
            "page": h["page"],
            "text": "",
        }
        for h in hymns
    ]


def run(source: str, max_pages: int | None = None, on_progress=None) -> dict:
    """Full pipeline: load pages, extract hymns, write jsonl, make chunks, write jsonl."""
    pages = load_pages(source)
    hymns, agent_stats = extract_hymns(pages, max_pages, on_progress)
    if agent_stats["windows"] and agent_stats["failed_windows"] == agent_stats["windows"]:
        # Nothing usable came back: keep the previous output files instead of overwriting them with empty ones
        raise ExtractionFailed(
            f"Hymn extraction failed: {agent_stats.get('first_error', 'all LLM windows failed')}"
        )
    chunks = make_chunks(hymns)

    os.makedirs(DATA_DIR, exist_ok=True)
    write_jsonl(os.path.join(DATA_DIR, f"{source}_hymns.jsonl"), hymns)
    write_jsonl(os.path.join(DATA_DIR, f"{source}_chunks.jsonl"), chunks)

    return {
        "source": source,
        "pages": len(pages),
        "hymns": len(hymns),
        "chunks": len(chunks),
        "agent": agent_stats,
    }


# Back-compat alias
PAGES_FILES = SOURCES
context_phase = extract_hymns
chunking_phase = make_chunks
