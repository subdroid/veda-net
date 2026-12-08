"""Step 1 of chunking: find hymn boundaries in the ingested pages.

Called only from pipeline.extract_hymns() → run(). Overview: chunking/README.md.

Flow: group pages by Veda → sliding windows of 2 pages → LLM picks heading line numbers →
regex validates → assemble spans into hymn records.

The model never copies scripture; it returns line indices and labels, and Python slices the text.

Env: LLM_BASE_URL, LLM_MODEL, CONTEXT_WORKERS (see README).
"""
import os
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable, Literal

from langchain_openai import ChatOpenAI
from pydantic import BaseModel

LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "http://localhost:8001/v1")
LLM_MODEL = os.environ.get("LLM_MODEL", "qwen3-4b")
WORKERS = int(os.environ.get("CONTEXT_WORKERS", "8"))
ATTEMPTS = 2

# First line of each body page -> which Veda it belongs to
VEDA_HEADERS = [
    ("rig veda", "Rig Veda"),
    ("yajur veda", "Yajur Veda"),
    ("sama veda", "Sama Veda"),
    ("atharva veda", "Atharva Veda"),
]

# What a heading looks like in each translation (deterministic context for the model)
FORMAT_HINTS = {
    "Rig Veda": (
        'Division headings look like "RIG VEDA − BOOK THE FIRST" (label "BOOK THE FIRST"). '
        'Hymn headings look like "HYMN I. Agni." (label "I", title "Agni."). '
        'Verse lines start with a plain number such as "1 I Laud Agni" and are NOT headings.'
    ),
    "Yajur Veda": (
        'Division headings look like "KANDA I" or "PRAPATHAKA V" (label as printed, e.g. "PRAPATHAKA V"). '
        'A unit (kind "hymn") starts at a reference line such as "i. 7. 8." or "v. 5. 1." '
        "(label is the reference as printed). The lettered lines (a, b, c) and the prose that follow "
        "are NOT headings."
    ),
    "Sama Veda": (
        'Hymn headings are a roman numeral followed by a title on one line, e.g. "XV Indra" '
        '(label "XV", title "Indra"). Verse lines start with "1." and are NOT headings. '
        'Division headings look like "BOOK I", "CHAPTER II" or "DECADE III AGNI" (kind "division").'
    ),
    "Atharva Veda": (
        'Hymn headings look like "IV, 10. The pearl and its shell as an amulet." '
        '(label "IV, 10", title the rest, which may continue on the next line). '
        'Lines such as "{06029}" are NOT headings. Verse lines start with "1." and are NOT headings. '
        'This translation has no division headings: report hymns only.'
    ),
}

# Loose patterns that MARK candidate heading lines (high recall; the model decides)
CANDIDATE_RES = {
    "Rig Veda": re.compile(r"^\s*(HYMN\s+[IVXLC1]+\b|.*\bBOOK THE\b)"),
    "Yajur Veda": re.compile(r"^\s*([ivxl]+\.\s*\d+\.\s*\d+\.?\s*$|KANDA\b|PRAPATHAKA\b)"),
    "Sama Veda": re.compile(r"^\s*([IVXLC]+\s+\S|(BOOK|CHAPTER|DECADE)\s+[IVXL]+\b)"),
    "Atharva Veda": re.compile(r"^\s*[IVXL]+,\s*\d+\."),
}

# Division headings (kind "division"), parsed from the line by code: named groups label / level / title.
# Outer levels first: a new division resets every level below it.
DIVISION_LEVELS = {
    "Rig Veda": ["BOOK"],
    "Yajur Veda": ["KANDA", "PRAPATHAKA"],
    "Sama Veda": ["BOOK", "CHAPTER", "DECADE"],
    "Atharva Veda": [],  # no division headings: the book is part of each hymn label ("IV, 10")
}
DIVISION_RES = {
    "Rig Veda": re.compile(r"\b(?P<label>(?P<level>BOOK) THE [A-Z]+)\b"),
    "Yajur Veda": re.compile(r"^\s*(?P<label>(?P<level>KANDA|PRAPATHAKA)\s+[IVXL]+)\b"),
    "Sama Veda": re.compile(r"^\s*(?P<label>(?P<level>BOOK|CHAPTER|DECADE)\s+[IVXL]+)\b\s*(?P<title>.*?)\s*$"),
}

# Strict format of a real hymn heading line: group 1 = label, group 2 = title (if any).
# Code, not the model, reads the label and title from the line the model points at.
HYMN_HEADING_RES = {
    "Rig Veda": re.compile(r"^\s*HYMN\s+([IVXLC1]+)\b\.?\s*(.*?)\s*$"),
    "Yajur Veda": re.compile(r"^\s*([ivxl]+\.\s*\d+\.\s*\d+\.?)\s*()$"),
    "Sama Veda": re.compile(r"^\s*([IVXLC]+)\s+([A-Z][^,;:]{0,45}?)\s*$"),
    "Atharva Veda": re.compile(r"^\s*([IVXL]+,\s*\d+)\.\s*(.*?)\s*$"),
}

SYSTEM_PROMPT = """You are the Veda hymn extraction agent. You read two consecutive pages of the \
English translation of the {veda}. Every line is numbered. Report the lines that are HEADINGS.

- kind "division": a heading for a large part (book, kanda, prapathaka).
- kind "hymn": a heading that starts a hymn or section.
- line: the line number of the heading. label: the identifier exactly as printed. \
title: the rest of the heading text, or "" if none.
- Report headings only. Never report verse lines or ordinary text. A page may contain no headings, \
one heading, or many.
- Lines marked ► match a heading pattern. Confirm the real headings among them and skip the ones that \
are only ordinary text (for example a verse line that happens to start with "I"). Also report any real \
heading that is NOT marked.

{hint}"""


class Item(BaseModel):
    line: int
    kind: Literal["division", "hymn"]
    label: str
    title: str = ""


class WindowResult(BaseModel):
    items: list[Item]


_llm = None


def llm():
    global _llm
    if _llm is None:
        model = ChatOpenAI(
            model=LLM_MODEL,
            base_url=LLM_BASE_URL,
            api_key="not-needed",
            temperature=0,
            max_tokens=1500,
            # Qwen3 chat-template switch: no long <think> block, we want the JSON only
            extra_body={"chat_template_kwargs": {"enable_thinking": False}},
        )
        _llm = model.with_structured_output(WindowResult, method="json_schema")
    return _llm


# ---------------------------------------------------------------- page preparation


def veda_of(text: str) -> str | None:
    first = next((ln.strip().lower() for ln in text.split("\n") if ln.strip()), "")
    for key, name in VEDA_HEADERS:
        if key in first:
            return name
    return None


def clean_lines(text: str) -> list[str]:
    """Drop the running header and the page number; keep every other non-empty line."""
    lines = [ln.rstrip() for ln in text.split("\n") if ln.strip()]
    lines = lines[1:]  # running header
    if lines and lines[0].strip().isdigit():  # page number
        lines = lines[1:]
    return lines


def veda_runs(pages: list[dict], max_pages: int | None = None) -> dict[str, list[tuple[int, list[str]]]]:
    """Body pages grouped by Veda: {veda: [(page_number, cleaned_lines), ...]}. Front matter and
    table-of-contents pages have no Veda header and are skipped."""
    runs: dict[str, list[tuple[int, list[str]]]] = {}
    for p in pages:
        veda = veda_of(p["text"])
        if veda is None:
            continue
        runs.setdefault(veda, []).append((p["page"], clean_lines(p["text"])))
    if max_pages:
        runs = {v: r[:max_pages] for v, r in runs.items()}
    return runs


# ---------------------------------------------------------------- one window = two pages


def norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


def parse_heading(veda: str, kind: str, index: list[tuple[int, int, str]], n: int) -> dict | None:
    """Read (label, title, level) from window line n (1-based) if it is a well-formed heading of this kind."""
    text = index[n - 1][2]
    if kind == "division":
        rx = DIVISION_RES.get(veda)
        m = rx.search(text) if rx else None
        if not m:
            return None
        return {"label": m["label"].strip(), "title": (m.groupdict().get("title") or "").strip(), "level": m["level"]}

    m = HYMN_HEADING_RES[veda].match(text)
    if not m:
        return None
    label, title = m.group(1).strip(), m.group(2).strip()
    # A heading title can wrap onto the next line (e.g. Atharva)
    nxt = index[n][2].strip() if n < len(index) else ""
    if title and not title.endswith((".", "!", "?")) and nxt and not nxt[0].isdigit() and not candidate_line(veda, nxt):
        title = f"{title} {nxt}"[:200]
    return {"label": label, "title": title, "level": None}


def classify_heading(veda: str, index: list[tuple[int, int, str]], n: int) -> dict | None:
    """Decide from the line itself whether it is a division or a hymn heading (the model's kind is ignored:
    small models often call a hymn heading a division)."""
    for kind in ("division", "hymn"):
        parsed = parse_heading(veda, kind, index, n)
        if parsed:
            return {"kind": kind, **parsed}
    return None


def candidate_line(veda: str, text: str) -> bool:
    return bool(CANDIDATE_RES[veda].match(text))


def extract_window(veda: str, window: list[tuple[int, list[str]]]) -> tuple[list[dict], int]:
    """Ask the model for the headings in these (up to two) pages.

    Returns (markers, rejected_count). A marker is {page, idx, kind, level, label, title} where idx is
    the 0-based line index inside that page's cleaned lines.
    """
    index: list[tuple[int, int, str]] = []  # window line n-1 -> (page, idx, text)
    rendered = []
    candidate = CANDIDATE_RES[veda]
    for page, lines in window:
        rendered.append(f"=== page {page} ===")
        for i, text in enumerate(lines):
            index.append((page, i, text))
            mark = "► " if candidate.match(text) else ""
            rendered.append(f"{len(index)}| {mark}{text}")

    messages = [
        ("system", SYSTEM_PROMPT.format(veda=veda, hint=FORMAT_HINTS[veda])),
        ("human", "\n".join(rendered)),
    ]
    result = None
    for attempt in range(ATTEMPTS):
        try:
            result = llm().invoke(messages)
            break
        except Exception as e:
            if attempt == ATTEMPTS - 1:
                raise RuntimeError(f"LLM call failed for pages {[p for p, _ in window]}: {e}") from e

    markers, rejected, seen = [], 0, set()
    for item in result.items:
        if not 1 <= item.line <= len(index):
            rejected += 1
            continue

        # Models are sometimes one line off: snap to the nearest line that really is a heading
        n = next(
            (c for c in (item.line, item.line - 1, item.line + 1)
             if 1 <= c <= len(index) and c not in seen and classify_heading(veda, index, c)),
            None,
        )
        if n is None:
            # Line numbers drift on long windows: fall back to finding the line by the label the model named
            wanted = norm(item.label)
            n = next(
                (c for c in range(1, len(index) + 1)
                 if c not in seen and wanted
                 and (hit := classify_heading(veda, index, c))
                 and wanted in (norm(hit["label"]), norm(index[c - 1][2]))),
                None,
            )
        if n is None:
            rejected += 1
            continue

        seen.add(n)
        page, idx, _ = index[n - 1]
        markers.append({"page": page, "idx": idx, **classify_heading(veda, index, n)})
    return markers, rejected


# ---------------------------------------------------------------- assembling hymns


def assemble(veda: str, run: list[tuple[int, list[str]]], markers: list[dict]) -> list[dict]:
    """Turn heading markers into hymns: a hymn runs from its heading to the next heading."""
    flat = [(page, i, text) for page, lines in run for i, text in enumerate(lines)]
    position = {(page, i): n for n, (page, i, _) in enumerate(flat)}
    markers = sorted(
        (m for m in markers if (m["page"], m["idx"]) in position),
        key=lambda m: position[(m["page"], m["idx"])],
    )
    slug = veda.lower().replace(" ", "-")
    levels = DIVISION_LEVELS[veda]
    hymns, path = [], {}
    for k, m in enumerate(markers):
        nxt = markers[k + 1] if k + 1 < len(markers) else None
        unit = m["kind"] == "hymn"
        if m["kind"] == "division":
            # A new division resets every level below it (new Kanda -> Prapathaka starts over)
            depth = levels.index(m["level"])
            path = {lv: path[lv] for lv in levels[:depth] if lv in path}
            path[m["level"]] = " ".join(filter(None, [m["label"], m["title"]]))
            # The smallest division with no hymn heading under it is itself the unit
            # (e.g. a Sama "DECADE I Agni" followed directly by its verses)
            unit = m["level"] == levels[-1] and (nxt is None or nxt["kind"] == "division")
            if not unit:
                continue
        start = position[(m["page"], m["idx"])]
        end = position[(nxt["page"], nxt["idx"])] if nxt else len(flat)
        body = flat[start:end]
        parents = levels[:-1] if m["kind"] == "division" else levels
        hymns.append(
            {
                "hymn_id": f"{slug}-p{m['page']}-l{m['idx']}",
                "veda": veda,
                "division": " > ".join(path[lv] for lv in parents if lv in path),
                "label": m["label"],
                "title": m["title"],
                "page": m["page"],
                "end_page": body[-1][0],
                "text": "\n".join(t for _, _, t in body),
            }
        )
    return hymns


# ---------------------------------------------------------------- the whole run


def run(pages: list[dict], max_pages: int | None = None,
        on_progress: Callable[[int, int], None] | None = None) -> tuple[list[dict], dict]:
    """Extract all hymns. max_pages limits the body pages read per Veda (for quick tests).
    on_progress(windows_done, windows_total) is called after each window."""
    runs = veda_runs(pages, max_pages)

    jobs = []  # (veda, window)
    for veda, run_pages in runs.items():
        for i in range(0, len(run_pages), 2):  # two pages at a time
            jobs.append((veda, run_pages[i : i + 2]))

    def work(job):
        veda, window = job
        try:
            markers, rejected = extract_window(veda, window)
            return veda, markers, rejected, None
        except Exception as e:
            return veda, [], 0, str(e)

    # Results are collected as the windows finish (so progress is real) but kept in job order
    outcomes = [None] * len(jobs)
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {pool.submit(work, job): i for i, job in enumerate(jobs)}
        for done, fut in enumerate(as_completed(futures), 1):
            outcomes[futures[fut]] = fut.result()
            if on_progress:
                on_progress(done, len(jobs))

    markers_by_veda: dict[str, list[dict]] = {v: [] for v in runs}
    rejected, errors = 0, []
    for veda, markers, rej, err in outcomes:
        markers_by_veda[veda].extend(markers)
        rejected += rej
        if err:
            errors.append(err)

    hymns = []
    for veda, run_pages in runs.items():
        hymns.extend(assemble(veda, run_pages, markers_by_veda[veda]))

    stats = {
        "windows": len(jobs),
        "failed_windows": len(errors),
        "rejected_items": rejected,
        "hymns_by_veda": {v: sum(1 for h in hymns if h["veda"] == v) for v in runs},
    }
    if errors:
        stats["first_error"] = errors[0]
    return hymns, stats
