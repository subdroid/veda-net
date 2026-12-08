"""HTTP entrypoint for chunking. Usage: python chunking/app.py  (port 8100)

POST /chunking starts the job in the background and returns at once; poll GET /chunking/status for progress
(windows done / total), the same pattern as the extraction service.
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
from pydantic import BaseModel

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the repo root, so that "agents" can be imported

import pipeline

app = FastAPI(title="VANet chunking")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


class ChunkRequest(BaseModel):
    source: str
    max_pages: int | None = None  # limit body pages per Veda (testing)


# The one job state, guarded by a lock: the job thread writes it, the endpoints read it.
state: dict = {"state": "idle"}
lock = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _summary_path(source: str) -> str:
    return os.path.join(pipeline.DATA_DIR, f"{source}_chunking_summary.json")


def _run_job(job_id: str, source: str, max_pages: int | None) -> None:
    started = datetime.now(timezone.utc)

    def on_progress(done: int, total: int) -> None:
        elapsed = (datetime.now(timezone.utc) - started).total_seconds()
        eta = int(elapsed / done * (total - done)) if done else None
        with lock:
            if state.get("job_id") == job_id:
                state["progress"] = {"done": done, "total": total, "eta_seconds": eta}
                state["stage"] = f"Reading pages: {done}/{total} windows"

    try:
        result = pipeline.run(source, max_pages, on_progress)
        result["finished_at"] = _now()
        with open(_summary_path(source), "w", encoding="utf-8") as f:
            json.dump(result, f)
        with lock:
            state.update(state="done", stage="Finished", result=result, finished_at=_now())
    except (FileNotFoundError, pipeline.ExtractionFailed) as e:
        with lock:
            state.update(state="failed", stage="Failed", error=str(e)[:500], finished_at=_now())
    except Exception as e:  # the job must end in a visible state, whatever went wrong
        with lock:
            state.update(state="failed", stage="Failed", error=str(e)[:500], finished_at=_now())


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/chunking")
def chunking(req: ChunkRequest) -> dict:
    if req.source not in pipeline.SOURCES:
        raise HTTPException(status_code=400, detail=f"Unknown source: {req.source!r}")
    if pipeline._pages_path(req.source) is None:
        raise HTTPException(status_code=409, detail=f"{pipeline.SOURCES[req.source]} not found; run Ingest first")
    with lock:
        if state["state"] == "running":
            return {"status": "in_progress", "message": f"Chunking is already in progress ({state['stage']})",
                    "job_id": state["job_id"]}
        job_id = str(uuid.uuid4())
        state.clear()
        state.update(state="running", job_id=job_id, source=req.source, stage="Starting", started_at=_now(),
                     progress=None)
    threading.Thread(target=_run_job, args=(job_id, req.source, req.max_pages), daemon=True).start()
    return {"status": "started", "job_id": job_id}


@app.get("/chunking/status")
def status(source: str = "Vedas") -> dict:
    with lock:
        snapshot = json.loads(json.dumps(state))  # a copy, so the response never races the job thread
    last = None
    try:
        with open(_summary_path(source), encoding="utf-8") as f:
            last = json.load(f)  # survives restarts of this service
    except (OSError, ValueError):
        pass
    snapshot["last_result"] = last
    snapshot["server_time"] = _now()
    return snapshot


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8100)
