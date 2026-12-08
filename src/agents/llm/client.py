"""Shared LLM access for the extraction agents: one local vLLM model, structured JSON output.

Env:
  LLM_BASE_URL   OpenAI-compatible vLLM endpoint (default http://localhost:8001/v1)
  LLM_MODEL      served model name (default qwen3-4b)
"""
import os

from langchain_openai import ChatOpenAI

LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "http://localhost:8001/v1")
LLM_MODEL = os.environ.get("LLM_MODEL", "qwen3-4b")

_runnables: dict = {}


def _structured(schema, max_tokens: int):
    key = (schema, max_tokens)
    if key not in _runnables:
        model = ChatOpenAI(
            model=LLM_MODEL,
            base_url=LLM_BASE_URL,
            api_key="not-needed",
            temperature=0,
            max_tokens=max_tokens,
            # Qwen3 chat-template switch: no long <think> block, we want the JSON only
            extra_body={"chat_template_kwargs": {"enable_thinking": False}},
        )
        _runnables[key] = model.with_structured_output(schema, method="json_schema")
    return _runnables[key]


def ask(schema, system: str, human: str, max_tokens: int = 2000, attempts: int = 2):
    """One structured call. Returns an instance of `schema`; raises RuntimeError after `attempts` failures."""
    last = None
    for _ in range(attempts):
        try:
            result = _structured(schema, max_tokens).invoke([("system", system), ("human", human)])
            if result is not None:
                return result
            last = "empty response"
        except Exception as e:
            last = e
    raise RuntimeError(f"LLM call failed: {last}") from (last if isinstance(last, Exception) else None)
