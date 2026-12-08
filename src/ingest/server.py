"""Ingest API: the web app calls these endpoints.

Usage: python ingest/server.py   (listens on :8000)

A source is ingested once. "Already ingested" means its pages file exists in data/: the file is written under a
temporary name and renamed when complete, so its existence always means a finished ingest, even after a restart or a
crash. To ingest a source again, delete its pages file.
"""
import json
import os
import threading
import uuid
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from utils import extract_pages

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "data"

# dataset name (sent by the web app) -> PDF to ingest
SOURCES: dict[str, Path] = {"Vedas": ROOT / "Four Vedas - English Translation.pdf"}

app = FastAPI(title="VANet ingest API")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


class IngestRequest(BaseModel):
    source: str


# Sources being ingested right now, {source: job_id}, guarded by a mutex so that two simultaneous requests for the
# same source cannot both start. What is already finished is read from the disk, not remembered here.
running: dict[str, str] = {}
state_lock = threading.Lock()


def pages_file(source: str) -> Path | None:
    """The finished pages file of a source, matched case-insensitively (older runs wrote a lower-case name)."""
    want = f"{source}_pages.jsonl".lower()
    if OUT_DIR.is_dir():
        for p in OUT_DIR.iterdir():
            if p.name.lower() == want and p.stat().st_size > 0:
                return p
    return None


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/ingest")
def ingest(req: IngestRequest) -> dict:
    pdf = SOURCES.get(req.source)
    if pdf is None:
        raise HTTPException(status_code=400, detail=f"Unknown source: {req.source!r}")

    # Claim the source atomically: check and set under one lock
    job_id = str(uuid.uuid4())
    with state_lock:
        if req.source in running:
            return {
                "status": "in_progress",
                "message": f"{req.source} is already being ingested (job {running[req.source][:8]})",
                "source": req.source,
                "job_id": running[req.source],
            }
        done = pages_file(req.source)
        if done is None:
            running[req.source] = job_id
    if done is not None:
        return {
            "status": "already_ingested",
            "message": f"{req.source} is already ingested (to ingest it again, delete data/{done.name})",
            "source": req.source,
        }

    try:
        pages = extract_pages(pdf)
        OUT_DIR.mkdir(exist_ok=True)
        out_file = OUT_DIR / f"{req.source}_pages.jsonl"
        tmp = out_file.with_name(out_file.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            for p in pages:
                f.write(json.dumps(p, ensure_ascii=False) + "\n")
        os.replace(tmp, out_file)  # complete or absent, never half-written
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Ingest of {req.source} failed: {e}") from e
    finally:
        with state_lock:
            running.pop(req.source, None)

    return {"status": "ok", "job_id": job_id, "source": req.source, "pages": len(pages)}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)
