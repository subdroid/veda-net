"""Research API: the web app asks a question, the deep agent researches it in the background.

Usage: python research/app.py   (listens on :8300)

A research run takes from seconds to a few minutes on a local model, so POST /research/ask returns at once
with a job id and the caller polls GET /research/jobs/<id>. The job lists every step the agent took
(each tool call and what came back), so an answer can be traced to what it was based on.
One run at a time: the local model serves one agent well.
"""
import os
import re
import sys
import threading
import time
import uuid
from collections import OrderedDict
from datetime import datetime, timezone

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # the repo root, so that "agents" can be imported

from agents.research import agent as research_agent

RECURSION_LIMIT = 80  # LangGraph steps one run may take
DEADLINE_SECONDS = 600
KEEP_JOBS = 20

app = FastAPI(title="VANet research agent")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:3000"],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


class Question(BaseModel):
    question: str = Field(..., min_length=3, max_length=1000)


jobs: "OrderedDict[str, dict]" = OrderedDict()
lock = threading.Lock()
_agent = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _get_agent():
    global _agent
    if _agent is None:
        _agent = research_agent.build_agent()
    return _agent


def _text(content) -> str:
    """Message content as text (some models return a list of parts), without any <think> reasoning block."""
    if isinstance(content, list):
        content = "".join(p.get("text", "") if isinstance(p, dict) else str(p) for p in content)
    return re.sub(r"<think>.*?</think>", "", str(content or ""), flags=re.DOTALL).strip()


def _steps_from(message) -> list[dict]:
    """The visible steps in one agent message: tool calls, tool results, and plans."""
    kind = type(message).__name__
    out = []
    if kind == "AIMessage":
        for call in message.tool_calls or []:
            args = call.get("args") or {}
            if call["name"] == "write_todos":
                todos = "; ".join(t.get("content", "") for t in args.get("todos", []) if isinstance(t, dict))
                out.append({"kind": "plan", "tool": "write_todos", "args": {}, "text": todos})
            else:
                out.append({"kind": "call", "tool": call["name"], "args": args, "text": ""})
    elif kind == "ToolMessage":
        out.append({"kind": "result", "tool": message.name or "", "args": {}, "text": _text(message.content)[:1500]})
    return out


def _friendly(error: Exception) -> str:
    """Turn the two most likely model-server problems into an instruction instead of a stack-trace message."""
    text = str(error)
    if "enable-auto-tool-choice" in text or "tool-call-parser" in text:
        return "The model server (vLLM) was not started with tool calling. Restart it with: bash model_serve/serve_vllm.sh"
    if "Connection error" in text or error.__class__.__name__ in ("APIConnectionError", "ConnectError"):
        return f"The model server (vLLM) is not reachable at {research_agent.LLM_BASE_URL}. Start it with: bash model_serve/serve_vllm.sh"
    return f"{error.__class__.__name__}: {text}"[:400]


def _run_job(job_id: str, question: str) -> None:
    t0 = time.time()
    answer, failure = None, None
    try:
        stream = _get_agent().stream(
            {"messages": [{"role": "user", "content": question}]},
            config={"recursion_limit": RECURSION_LIMIT},
            stream_mode="updates",
        )
        for chunk in stream:
            if time.time() - t0 > DEADLINE_SECONDS:
                failure = f"Stopped after {DEADLINE_SECONDS} seconds without an answer."
                break
            for update in chunk.values():
                messages = update.get("messages") if isinstance(update, dict) else None
                if messages is None:
                    continue
                messages = getattr(messages, "value", messages)  # LangGraph may wrap a replaced list
                for m in messages:
                    new = _steps_from(m)
                    if new:
                        with lock:
                            jobs[job_id]["steps"].extend(new)
                    if type(m).__name__ == "AIMessage" and not m.tool_calls and _text(m.content):
                        answer = _text(m.content)
    except Exception as e:  # the job must end in a visible state, whatever went wrong
        failure = _friendly(e)

    with lock:
        job = jobs[job_id]
        job["seconds"] = round(time.time() - t0, 1)
        job["finished_at"] = _now()
        if answer and not failure:
            job.update(state="done", answer=answer)
        else:
            job.update(state="failed", error=failure or "The agent finished without an answer.")


def _running() -> dict | None:
    return next((j for j in jobs.values() if j["state"] == "running"), None)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/research/ask")
def ask(q: Question) -> dict:
    with lock:
        busy = _running()
        if busy:
            return {"status": "in_progress", "message": f"Another question is being researched ({busy['question'][:60]}...)",
                    "job_id": busy["id"]}
        job_id = str(uuid.uuid4())
        jobs[job_id] = {"id": job_id, "question": q.question.strip(), "state": "running", "steps": [], "answer": None,
                        "error": None, "started_at": _now(), "finished_at": None, "seconds": None}
        while len(jobs) > KEEP_JOBS:
            jobs.popitem(last=False)
    threading.Thread(target=_run_job, args=(job_id, q.question.strip()), daemon=True).start()
    return {"status": "started", "job_id": job_id}


@app.get("/research/jobs/{job_id}")
def job(job_id: str) -> dict:
    with lock:
        j = jobs.get(job_id)
        if j is None:
            raise HTTPException(status_code=404, detail="No such research job (the service may have restarted).")
        out = dict(j, steps=list(j["steps"]))
    if out["state"] == "running":
        out["seconds"] = round((datetime.now(timezone.utc) - datetime.fromisoformat(out["started_at"])).total_seconds(), 1)
    return out


@app.get("/research/latest")
def latest() -> dict:
    """The most recent job, so the page can show it again after a reload."""
    with lock:
        j = next(reversed(jobs.values()), None)
        out = dict(j, steps=list(j["steps"])) if j else None
    return {"job": out}


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8300)
