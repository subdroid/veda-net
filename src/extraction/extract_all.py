"""Run the frozen ontology over every hymn. Resumable and stoppable.

A full run takes hours on a local model, so:
  * every finished hymn is appended to <source>_extractions.jsonl at once; a rerun skips hymns already in it;
  * a crash that leaves a half-written last line is repaired on the next start;
  * hymns are processed round-robin across the Vedas, so a partial run is representative of all four;
  * a stop request lets the hymns in flight finish, then ends cleanly (resume later);
  * if the ontology (or the extraction method) changed since the last run, the old results are kept as .bak and
    the run starts over, because mixing two ontologies in one graph would be meaningless.

Each hymn goes through two agents: the description agent writes a short description (cached in
<source>_descriptions.jsonl, which the ontology build fills for its sample), then the extraction agent reads
the verses with that description as context. Both results are kept: the description in the hymn's record too.
"""
import hashlib
import json
import os
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed

from agents.entity_extraction.agent import extract_hymn
from agents.hymn_description.agent import describe_hymn
from agents.ontology import model as ont

WORKERS = int(os.environ.get("EXTRACT_WORKERS", "8"))
PIPELINE = "describe+extract-v1"  # part of the signature: a change of method must not mix with older results


# ---------------------------------------------------------------- inputs


def load_ontology(data_dir: str, source: str) -> ont.Ontology:
    path = os.path.join(data_dir, f"{source}_ontology.json")
    if not os.path.exists(path):
        raise FileNotFoundError(f"{source}_ontology.json not found: build the ontology first")
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    return ont.Ontology(version=d["version"], entity_types=d["entity_types"], relation_types=d["relation_types"])


def signature(onto: ont.Ontology) -> str:
    """Identity of the schema and the extraction method (not of the numbers around the ontology)."""
    body = json.dumps(
        {"e": [t.model_dump() for t in onto.entity_types], "r": [r.model_dump() for r in onto.relation_types],
         "p": PIPELINE},
        sort_keys=True,
    )
    return hashlib.sha1(body.encode()).hexdigest()[:12]


def interleave(hymns: list[dict]) -> list[dict]:
    """Round-robin across the Vedas, keeping file order inside each."""
    by_veda: dict[str, list[dict]] = {}
    for h in hymns:
        by_veda.setdefault(h["veda"], []).append(h)
    out = []
    for i in range(max((len(v) for v in by_veda.values()), default=0)):
        out += [v[i] for v in by_veda.values() if i < len(v)]
    return out


def load_done(path: str) -> dict[str, dict]:
    """Records already extracted, {hymn_id: record}. Repairs a file whose last line was cut off."""
    return load_keyed(path)


def load_keyed(path: str) -> dict[str, dict]:
    """The records of a jsonl file, {hymn_id: record}. Repairs a file whose last line was cut off."""
    done: dict[str, dict] = {}
    if not os.path.exists(path):
        return done
    good, bad = [], 0
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                rec = json.loads(line)
            except ValueError:
                bad += 1
                continue
            done[rec["hymn_id"]] = rec
            good.append(json.dumps(rec, ensure_ascii=False) + "\n")
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        ends_clean = f.tell() == 0 or (f.seek(-1, os.SEEK_END) or f.read(1)) == b"\n"
    if bad or not ends_clean:  # rewrite so that new lines are appended to a clean file
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.writelines(good)
        os.replace(tmp, path)
    return done


def ensure_trailing_newline(path: str) -> None:
    """So that appending never glues a new record onto a half-written last line."""
    if os.path.exists(path) and os.path.getsize(path) > 0:
        with open(path, "rb+") as f:
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":
                f.write(b"\n")


# ---------------------------------------------------------------- summary


def summarize(records: list[dict]) -> dict:
    """Per-Veda quality numbers: the drift check for an ontology built from a small pilot."""
    by_veda: dict[str, list[dict]] = {}
    for r in records:
        by_veda.setdefault(r["veda"], []).append(r)

    def block(rs: list[dict]) -> dict:
        c = Counter()
        for r in rs:
            c.update(r["counts"])
        ents = [e for r in rs for e in r["entities"]]
        n_other = sum(1 for e in ents if e["type"] == ont.OTHER)
        proposed_rel = c["relations_proposed"] - c["relations_type_assertions"]
        kept = sum(len(r["relations"]) for r in rs)
        return {
            "hymns": len(rs),
            "entities": len(ents),
            "relations": kept,
            "entity_grounding_rate": round((c["entities_proposed"] - c["entities_ungrounded"]) / c["entities_proposed"], 3) if c["entities_proposed"] else 0.0,
            "relation_kept_rate": round(kept / proposed_rel, 3) if proposed_rel else 0.0,
            "other_rate": round(n_other / len(ents), 3) if ents else 0.0,
            "top_other_proposals": dict(Counter(e["proposed_type"] for e in ents if e["type"] == ont.OTHER and e["proposed_type"]).most_common(6)),
        }

    return {"overall": block(records), "by_veda": {v: block(rs) for v, rs in by_veda.items()}}


def report_text(source: str, onto: ont.Ontology, summary: dict, total: int, failed: list[dict]) -> str:
    o = summary["overall"]
    lines = [
        f"# Extraction report: {source}",
        "",
        f"Ontology v{onto.version} ({signature(onto)}). {o['hymns']} of {total} hymns extracted, {len(failed)} failed in the last run.",
        f"{o['entities']} entities and {o['relations']} relations.",
        "",
        "| Veda | hymns | entities | relations | entity grounding | relations kept | OTHER rate |",
        "|---|---|---|---|---|---|---|",
    ]
    for v, b in summary["by_veda"].items():
        lines.append(f"| {v} | {b['hymns']} | {b['entities']} | {b['relations']} | {b['entity_grounding_rate']} | {b['relation_kept_rate']} | {b['other_rate']} |")
    lines += ["", "A high OTHER rate in one Veda means the ontology (built from a small pilot) does not fit it well.", ""]
    for v, b in summary["by_veda"].items():
        if b["top_other_proposals"]:
            lines.append(f"- {v}: types the extractor wished for: {b['top_other_proposals']}")
    if failed:
        lines += ["", "## Failed hymns (retry by running again)", ""] + [f"- {f['hymn_id']}: {f['error']}" for f in failed[:30]]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- the run


def run(source: str, data_dir: str, instruction_path: str, limit: int | None = None,
        on_event=None, stop: threading.Event | None = None) -> dict:
    """Extract every hymn not yet done. Returns a summary; summary['complete'] says whether all hymns are done."""
    emit = on_event or (lambda e: None)
    onto = load_ontology(data_dir, source)
    hymns_path = os.path.join(data_dir, f"{source}_hymns.jsonl")
    if not os.path.exists(hymns_path):
        raise FileNotFoundError(f"{source}_hymns.jsonl not found: run Ingest and Chunk first")
    with open(hymns_path, encoding="utf-8") as f:
        hymns = [json.loads(line) for line in f]
    with open(instruction_path, encoding="utf-8") as f:
        instruction = f.read()

    out = os.path.join(data_dir, f"{source}_extractions.jsonl")
    meta_path = os.path.join(data_dir, f"{source}_extractions_meta.json")
    sig = signature(onto)
    if os.path.exists(meta_path) and os.path.exists(out):
        with open(meta_path, encoding="utf-8") as f:
            old = json.load(f).get("signature")
        if old != sig:
            os.replace(out, out + ".bak")
            emit({"event": "ontology_changed", "reason": "the ontology changed since the last run; old results kept as .bak"})
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump({"signature": sig, "ontology_version": onto.version}, f)

    desc_path = os.path.join(data_dir, f"{source}_descriptions.jsonl")
    descriptions = load_keyed(desc_path)  # {hymn_id: description record}, read-only while the workers run
    done = load_done(out)
    targets = interleave(hymns)
    if limit:
        targets = targets[:limit]
    target_ids = {h["hymn_id"] for h in targets}
    todo = [h for h in targets if h["hymn_id"] not in done]
    total = len(targets)
    already = total - len(todo)
    emit({"event": "extract_start", "total": total, "already_done": already})

    t0 = time.time()
    failed: list[dict] = []
    n_ok = 0

    def work(h: dict):
        if stop is not None and stop.is_set():
            return h, "skipped", None
        stage = "description"
        try:
            known = descriptions.get(h["hymn_id"])
            new = None if known else {"hymn_id": h["hymn_id"], **describe_hymn(h)}
            desc = {k: v for k, v in (known or new).items() if k != "hymn_id"}
            stage = "extraction"
            rec = extract_hymn(h, onto, instruction, description=desc)
            rec["description"] = desc
            rec["ontology_version"] = onto.version
            return h, "ok", (rec, new)
        except Exception as e:  # one bad hymn must not end a run of hours
            return h, "failed", f"{stage}: {e}"[:300]

    ensure_trailing_newline(desc_path)
    with open(out, "a", encoding="utf-8") as sink, open(desc_path, "a", encoding="utf-8") as desc_sink, \
            ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for fut in as_completed([pool.submit(work, h) for h in todo]):
            h, status, payload = fut.result()
            if status == "skipped":
                continue
            if status == "ok":
                rec, new_description = payload
                sink.write(json.dumps(rec, ensure_ascii=False) + "\n")
                sink.flush()
                if new_description:  # a description made now is kept for reuse (a rerun, the ontology build)
                    desc_sink.write(json.dumps(new_description, ensure_ascii=False) + "\n")
                    desc_sink.flush()
                    descriptions[h["hymn_id"]] = new_description
                done[h["hymn_id"]] = rec
                n_ok += 1
            else:
                failed.append({"hymn_id": h["hymn_id"], "error": payload})
            elapsed = time.time() - t0
            finished = n_ok + len(failed)
            eta = round(elapsed / finished * (len(todo) - finished)) if finished else None
            emit({"event": "extract_progress", "done": already + n_ok, "total": total, "failed": len(failed),
                  "elapsed": round(elapsed), "eta_seconds": eta})

    records = [r for hid, r in done.items() if hid in target_ids]
    summary = summarize(records)
    complete = len(records) == total
    stopped = bool(stop is not None and stop.is_set()) and not complete

    report_path = os.path.join(data_dir, f"{source}_extraction_report.md")
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(report_text(source, onto, summary, total, failed))
    with open(os.path.join(data_dir, f"{source}_extraction_failures.jsonl"), "w", encoding="utf-8") as f:
        f.writelines(json.dumps(x) + "\n" for x in failed)

    result = {
        "complete": complete,
        "stopped": stopped,
        "done": len(records),
        "total": total,
        "failed": len(failed),
        "entities": summary["overall"]["entities"],
        "relations": summary["overall"]["relations"],
        "ontology_version": onto.version,
        "by_veda": summary["by_veda"],
        "report": os.path.basename(report_path),
        "seconds": round(time.time() - t0),
    }
    with open(os.path.join(data_dir, f"{source}_extraction_summary.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
    return result
