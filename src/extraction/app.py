"""Extraction API: starts the long jobs of the knowledge-graph pipeline in the background and reports progress.

Usage: python extraction/app.py   (listens on :8200)

Jobs (one at a time: the local model serves one job well):
  ontology  builds the ontology in one pass from descriptions of a sample (a few minutes)
  extract   run that ontology over every hymn, resumable, stoppable   (hours)
  graph     resolve entities and load the graph into Neo4j            (minutes)
Each POST returns at once; poll GET /extraction/status.
"""
import json
import os
import sys
import threading
import uuid
from datetime import datetime, timezone

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the repo root, so that "agents" can be imported

import extract_all
import graph_api
import graph_build
import run as runner

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(os.path.dirname(HERE), "data")
INSTRUCTION = os.path.join(os.path.dirname(HERE), "agents", "ontology", "instruction.txt")
SOURCES = {"Vedas"}

app = FastAPI(title="VANet extraction API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


app.include_router(graph_api.router)  # read-only graph queries for the Explorer


class OntologyRequest(BaseModel):
    source: str
    sample: int = Field(50, ge=8, le=200)  # hymns described to build the ontology from


class RunRequest(BaseModel):
    source: str
    limit: int | None = Field(None, ge=1)  # only the first N hymns (round-robin over the Vedas), for a trial


class SourceRequest(BaseModel):
    source: str


# The one job state, guarded by a lock: the job thread writes it, the endpoints read it.
state: dict = {"state": "idle"}
lock = threading.Lock()
stop_event = threading.Event()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


_JOB_NAME = {"ontology": "An ontology", "extract": "An extraction", "graph": "A graph"}


def _eta(seconds: int | None) -> str:
    if seconds is None:
        return ""
    h, m = divmod(seconds // 60, 60)
    return f", about {h} h {m} min left" if h else f", about {max(m, 1)} min left"


def _stage(e: dict) -> str | None:
    """Plain-language progress text for an event (None = keep the current text)."""
    ev = e["event"]
    if ev == "sample":
        return f"Sampled {e['hymns']} hymns across the Vedas"
    if ev == "describe_progress":
        return f"Describing the sample: {e['done']}/{e['total']} hymns"
    if ev == "induce_stage":
        return e["stage"]
    if ev == "built":
        return "Writing the report"
    if ev == "ontology_changed":
        return "The ontology changed since the last run: starting the extraction over"
    if ev == "extract_start":
        return f"Extracting: {e['already_done']}/{e['total']} hymns already done"
    if ev == "extract_progress":
        if stop_event.is_set():
            return f"Stopping after the hymns in flight ({e['done']}/{e['total']} done)"
        failed = f", {e['failed']} failed" if e["failed"] else ""
        return f"Extracting: {e['done']}/{e['total']} hymns{failed}{_eta(e.get('eta_seconds'))}"
    if ev == "graph_stage":
        return e["stage"]
    return None


def _brief(e: dict) -> dict:
    out = {"t": e.get("t"), "event": e["event"]}
    for k in ("reason", "error", "stage"):
        if e.get(k):
            out[k] = str(e[k])[:200]
    return out


def _run_job(job_id: str, fn) -> None:
    def on_event(e: dict) -> None:
        with lock:
            if state.get("job_id") != job_id:
                return
            stage = _stage(e)
            if stage:
                state["stage"] = stage
            if e["event"] in ("extract_progress", "describe_progress"):
                state["progress"] = {k: e.get(k) for k in ("done", "total", "failed", "eta_seconds")}
            elif e["event"] == "extract_start":
                state["progress"] = {"done": e["already_done"], "total": e["total"], "failed": 0, "eta_seconds": None}
            elif e["event"] in ("induce_stage", "graph_stage", "built"):
                state["progress"] = None  # a step with no count: the page shows a moving bar instead
            if e["event"] not in ("describe_progress", "extract_progress"):
                state["events"] = (state["events"] + [_brief(e)])[-25:]

    try:
        out = fn(on_event)
        with lock:
            if out.get("stopped"):
                state.update(state="stopped", stage=f"Stopped at {out['done']}/{out['total']} hymns. Run again to resume.",
                             result=out, finished_at=_now())
            else:
                state.update(state="done", stage="Finished", result=out, finished_at=_now())
    except Exception as e:  # the job must end in a visible state, whatever went wrong
        with lock:
            state.update(state="failed", stage="Failed", error=str(e)[:500], finished_at=_now())


def _start(kind: str, source: str, fn) -> dict:
    with lock:
        if state["state"] == "running":
            return {
                "status": "in_progress",
                "message": f"{_JOB_NAME.get(state['kind'], 'A')} job is already in progress ({state['stage']})",
                "job_id": state["job_id"],
                "kind": state["kind"],
            }
        job_id = str(uuid.uuid4())
        stop_event.clear()
        state.clear()
        state.update(state="running", kind=kind, job_id=job_id, source=source, stage="Starting", started_at=_now(),
                     events=[], progress=None)
    threading.Thread(target=_run_job, args=(job_id, fn), daemon=True).start()
    return {"status": "started", "job_id": job_id, "kind": kind}


def _need(source: str, filename: str, hint: str) -> None:
    if source not in SOURCES:
        raise HTTPException(status_code=400, detail=f"Unknown source: {source!r}")
    path = os.path.join(DATA_DIR, filename.format(source=source))
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        raise HTTPException(status_code=409, detail=hint)


def _read_json(name: str) -> dict | None:
    path = os.path.join(DATA_DIR, name)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _last_result(source: str) -> dict | None:
    """Summary of the ontology already on disk (survives restarts of this service)."""
    d = _read_json(f"{source}_ontology.json")
    if d is None:
        return None
    build = d.get("build", {})
    path = os.path.join(DATA_DIR, f"{source}_ontology.json")
    return {
        "version": d.get("version"),
        "entity_types": len(d.get("entity_types", [])),
        "relation_types": len(d.get("relation_types", [])),
        "coverage_gaps": build.get("gaps_after", []),
        "sample": build.get("sample"),
        "written": datetime.fromtimestamp(os.path.getmtime(path), timezone.utc).isoformat(timespec="seconds"),
    }


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/extraction/ontology")
def start_ontology(req: OntologyRequest) -> dict:
    _need(req.source, "{source}_hymns.jsonl", f"{req.source}_hymns.jsonl not found; run Ingest and Chunk first")
    return _start("ontology", req.source, lambda on_event: runner.execute(
        req.source, req.sample, 7, INSTRUCTION, DATA_DIR, on_event))


@app.get("/extraction/ontology")
def get_ontology(source: str = "Vedas") -> dict:
    """The ontology as built, with how it was built and the descriptions of the hymns it was built from."""
    d = _read_json(f"{source}_ontology.json")
    if d is None:
        raise HTTPException(status_code=404, detail="No ontology yet: build it first.")
    build = dict(d.get("build", {}))
    wanted = set(build.pop("sample_ids", []))
    described = extract_all.load_keyed(os.path.join(DATA_DIR, f"{source}_descriptions.jsonl"))
    titles: dict[str, dict] = {}
    hymns_path = os.path.join(DATA_DIR, f"{source}_hymns.jsonl")
    if wanted and os.path.exists(hymns_path):
        with open(hymns_path, encoding="utf-8") as f:
            for line in f:
                h = json.loads(line)
                if h["hymn_id"] in wanted:
                    titles[h["hymn_id"]] = {"veda": h["veda"], "label": h["label"], "title": h["title"]}
    descriptions = [{"hymn_id": i, **titles.get(i, {}), **{k: v for k, v in described[i].items() if k != "hymn_id"}}
                    for i in sorted(wanted) if i in described]
    return {
        "instruction": d.get("instruction", ""),
        "version": d.get("version"),
        "entity_types": d.get("entity_types", []),
        "relation_types": d.get("relation_types", []),
        "build": build,
        "descriptions": descriptions,
    }


@app.post("/extraction/run")
def start_extraction(req: RunRequest) -> dict:
    _need(req.source, "{source}_hymns.jsonl", f"{req.source}_hymns.jsonl not found; run Ingest and Chunk first")
    _need(req.source, "{source}_ontology.json", "No ontology yet: build the ontology first")
    return _start("extract", req.source, lambda on_event: extract_all.run(
        req.source, DATA_DIR, INSTRUCTION, req.limit, on_event, stop_event))


@app.post("/extraction/stop")
def stop_extraction() -> dict:
    with lock:
        if state["state"] != "running" or state.get("kind") != "extract":
            raise HTTPException(status_code=409, detail="No extraction is running")
        stop_event.set()
        state["stage"] = "Stopping: finishing the hymns in flight"
    return {"status": "stopping"}


@app.post("/extraction/graph")
def start_graph(req: SourceRequest) -> dict:
    _need(req.source, "{source}_extractions.jsonl", "No extractions yet: run the extraction first")
    return _start("graph", req.source, lambda on_event: graph_build.build(req.source, DATA_DIR, on_event=on_event))


@app.get("/extraction/status")
def status(source: str = "Vedas") -> dict:
    with lock:
        snapshot = json.loads(json.dumps(state))  # a copy, so the response never races the job thread
    snapshot["last_result"] = _last_result(source)  # the ontology
    snapshot["last_extraction"] = _read_json(f"{source}_extraction_summary.json")
    snapshot["last_graph"] = _read_json(f"{source}_graph_summary.json")
    snapshot["server_time"] = _now()
    return snapshot


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8200)
