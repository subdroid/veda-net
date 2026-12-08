"""Build the ontology from a stratified sample of hymns, in a single pass.

Usage (from the project root, with vLLM running):
    .venv/bin/python extraction/run.py                # 50 hymns
    .venv/bin/python extraction/run.py --sample 12    # a quick try

Steps: sample hymns (a fixed share from each Veda) -> describe each one -> the ontology agent builds the ontology
from the descriptions. There is no pilot extraction and no review loop: read the result on the Ontology page of the
web app, and if you do not like it, change the prompts (agents/ontology/agent.py) and build again.

Reads  data/<source>_hymns.jsonl  and  agents/ontology/instruction.txt
Writes data/<source>_ontology.json            the ontology, with how it was built (sample, coverage check)
       data/<source>_descriptions.jsonl       a description per hymn (the full extraction run adds the rest)
       data/<source>_ontology_report.md       readable summary
The previous ontology, if there was one, is kept as <source>_ontology.prev.json.
"""
import argparse
import json
import os
import random
import shutil
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the repo root, so that "agents" can be imported

import extract_all
from agents.hymn_description.agent import describe_hymn
from agents.ontology import agent as ontology_agent
from agents.ontology import model as ont

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
WORKERS = int(os.environ.get("EXTRACT_WORKERS", "8"))
MIN_DESCRIBED = 8  # fewer descriptions than this cannot support an ontology

# Share of the sample taken from each Veda: the corpora differ a lot (praise, ritual prose, charms), so all must be seen
QUOTA = {"Rig Veda": 0.35, "Yajur Veda": 0.25, "Sama Veda": 0.15, "Atharva Veda": 0.25}


def sample_hymns(hymns: list[dict], n: int, seed: int) -> list[dict]:
    """Stratified sample: a quota per Veda, spread across divisions, hymns of workable length."""
    rng = random.Random(seed)
    out = []
    for veda, share in QUOTA.items():
        want = max(2, round(n * share))
        pool = [h for h in hymns if h["veda"] == veda and 300 <= len(h["text"]) <= 5000]
        by_div: dict[str, list[dict]] = {}
        for h in pool:
            by_div.setdefault(h["division"] or "-", []).append(h)
        for group in by_div.values():
            rng.shuffle(group)
        divisions = list(by_div)
        rng.shuffle(divisions)
        picked: list[dict] = []
        while len(picked) < want and any(by_div.values()):
            for d in divisions:
                if by_div[d] and len(picked) < want:
                    picked.append(by_div[d].pop())
        out.extend(picked)
    return out


def write_text(path: str, text: str) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def report(instruction: str, onto: ont.Ontology, info: dict) -> str:
    lines = [
        "# Ontology report",
        "",
        f"Instruction: {instruction.strip()}",
        "",
        f"Built {info['built_at']} in a single pass from the descriptions of {info['sample']} hymns "
        f"({', '.join(f'{v}: {n}' for v, n in info['per_veda'].items())}).",
        f"{len(onto.entity_types)} entity types and {len(onto.relation_types)} relation types (four of them reserved).",
        "",
        "## Coverage check",
        "",
        f"Kinds of things the instruction names: {', '.join(info['categories']) or '(none found)'}.",
        f"Missing before the fill step: {', '.join(info['gaps_before']) or 'none'}. "
        f"Still missing after it: {', '.join(info['gaps_after']) or 'none'}.",
        "",
        "## Entity type taxonomy",
        "",
        ont.tree_text(onto),
        "",
        "## Relation vocabulary",
        "",
    ]
    for r in onto.relation_types:
        lines.append(f"- `{r.name}` ({'|'.join(r.source_types)} -> {'|'.join(r.target_types)}): {r.definition}")
    if info.get("failed_vedas"):
        lines += ["", "## Problems", ""] + [f"- {f['veda']}: {f['error']}" for f in info["failed_vedas"]]
    if info["merge"] != "model":
        lines += ["", f"Note: the merge step used a fallback ({info['merge']})."]
    return "\n".join(lines) + "\n"


def execute(source: str, n_sample: int, seed: int, instruction_path: str, data_dir: str, on_event=None) -> dict:
    """Build the ontology and write all outputs. Used by the CLI and by the service.

    Raises FileNotFoundError if the hymns file is missing. Returns a short summary."""
    emit = on_event or (lambda e: None)
    hymns_path = os.path.join(data_dir, f"{source}_hymns.jsonl")
    if not os.path.exists(hymns_path):
        raise FileNotFoundError(f"{source}_hymns.jsonl not found in {data_dir}: run Ingest and Chunk first")
    with open(hymns_path, encoding="utf-8") as f:
        hymns = [json.loads(line) for line in f]
    with open(instruction_path, encoding="utf-8") as f:
        instruction = f.read()

    t0 = time.time()
    sample = sample_hymns(hymns, n_sample, seed)
    emit({"event": "sample", "hymns": len(sample), "of": len(hymns),
          "per_veda": {v: sum(1 for h in sample if h["veda"] == v) for v in QUOTA}})

    # 1. describe every sampled hymn (descriptions already on disk are reused)
    desc_path = os.path.join(data_dir, f"{source}_descriptions.jsonl")
    cached = extract_all.load_keyed(desc_path)
    todo = [h for h in sample if h["hymn_id"] not in cached]
    attempted, failures = len(sample) - len(todo), []
    extract_all.ensure_trailing_newline(desc_path)
    with open(desc_path, "a", encoding="utf-8") as sink, ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = {pool.submit(describe_hymn, h): h for h in todo}
        for fut in as_completed(futures):
            h = futures[fut]
            try:
                rec = {"hymn_id": h["hymn_id"], **fut.result()}
            except RuntimeError as e:  # one hymn failing must not end the build
                failures.append({"hymn_id": h["hymn_id"], "error": str(e)[:200]})
            else:
                sink.write(json.dumps(rec, ensure_ascii=False) + "\n")
                sink.flush()
                cached[h["hymn_id"]] = rec
            attempted += 1
            emit({"event": "describe_progress", "done": attempted, "total": len(sample)})

    described = [h for h in sample if h["hymn_id"] in cached]
    if len(described) < MIN_DESCRIBED:
        raise RuntimeError(f"Only {len(described)} of {len(sample)} hymns could be described; need at least {MIN_DESCRIBED}"
                           + (f" ({failures[0]['error']})" if failures else ""))
    by_veda: dict[str, list[dict]] = {}
    for h in described:
        d = {k: v for k, v in cached[h["hymn_id"]].items() if k != "hymn_id"}
        by_veda.setdefault(h["veda"], []).append({"hymn_id": h["hymn_id"], "label": h["label"], "title": h["title"], "description": d})

    # 2. the ontology agent builds the ontology in one pass
    onto, info = ontology_agent.build(by_veda, instruction, emit)
    info.update(
        sample=len(described),
        per_veda={v: len(items) for v, items in by_veda.items()},
        sample_ids=[h["hymn_id"] for h in described],
        description_failures=failures,
        built_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
    )

    # 3. write, keeping the previous ontology
    os.makedirs(data_dir, exist_ok=True)
    onto_path = os.path.join(data_dir, f"{source}_ontology.json")
    if os.path.exists(onto_path):
        shutil.copyfile(onto_path, os.path.join(data_dir, f"{source}_ontology.prev.json"))
    final = {"instruction": instruction.strip(), **onto.model_dump(), "build": info}
    write_text(onto_path, json.dumps(final, indent=2, ensure_ascii=False))
    report_path = os.path.join(data_dir, f"{source}_ontology_report.md")
    write_text(report_path, report(instruction, onto, info))
    emit({"event": "built", "entity_types": len(onto.entity_types), "relation_types": len(onto.relation_types)})

    return {
        "version": onto.version,
        "entity_types": len(onto.entity_types),
        "relation_types": len(onto.relation_types),
        "coverage_gaps": info["gaps_after"],
        "sample": info["sample"],
        "per_veda": info["per_veda"],
        "report": os.path.basename(report_path),
        "seconds": round(time.time() - t0),
    }


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--source", default="Vedas")
    p.add_argument("--sample", type=int, default=50)
    p.add_argument("--seed", type=int, default=7)
    p.add_argument("--instruction", default=os.path.join(ROOT, "agents", "ontology", "instruction.txt"))
    p.add_argument("--data", default=os.path.join(ROOT, "data"))
    args = p.parse_args()

    def show(event: dict) -> None:
        if event["event"] == "describe_progress" and event["done"] % 10 and event["done"] != event["total"]:
            return  # one line per 10 hymns is enough on a terminal
        detail = {k: v for k, v in event.items() if k != "event" and v not in ([], "", None)}
        print(f"{event['event']}: {json.dumps(detail, ensure_ascii=False)[:300]}", flush=True)

    try:
        out = execute(args.source, args.sample, args.seed, args.instruction, args.data, show)
    except FileNotFoundError as e:
        sys.exit(str(e))
    print(f"\ndone in {out['seconds']}s -> {os.path.join(args.data, out['report'])}", flush=True)


if __name__ == "__main__":
    main()
