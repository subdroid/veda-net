"""The Veda research agent: a LangChain deep agent that answers questions from the knowledge graph.

`create_deep_agent` gives the agent a planning tool (a to-do list), a scratch filesystem and the
ability to hand work to a sub-agent; we add five tools that search the knowledge graph (kb_tools.py).
The model is the local Qwen3 served by vLLM, which must run with tool calling enabled
(model_serve/serve_vllm.sh does that).

Env:
  LLM_BASE_URL       OpenAI-compatible vLLM endpoint (default http://localhost:8001/v1)
  LLM_MODEL          served model name (default qwen3-4b)
  RESEARCH_PLANNING  "1" (default) gives the agent the write_todos planning tool
  RESEARCH_THINKING  "1" lets Qwen3 reason before it answers (slower, usually more careful)
"""
import os

from deepagents import create_deep_agent
from langchain.agents.middleware import TodoListMiddleware
from langchain_openai import ChatOpenAI

from agents.research.kb_tools import KB_TOOLS

LLM_BASE_URL = os.environ.get("LLM_BASE_URL", "http://localhost:8001/v1")
LLM_MODEL = os.environ.get("LLM_MODEL", "qwen3-4b")
PLANNING = os.environ.get("RESEARCH_PLANNING", "1") == "1"
THINKING = os.environ.get("RESEARCH_THINKING", "0") == "1"

SYSTEM_PROMPT = """You are the Veda research agent. You answer questions about the Vedas (the Rig Veda, Yajur Veda, \
Sama Veda and Atharva Veda) using ONLY a knowledge base built from English translations of the hymns. The knowledge \
base is a graph of entities (gods, seers, rituals, offerings, places...) and claims between them. Every claim carries \
the Veda it comes from, a quote from the text and the source hymn.

How to work:
1. Always look up every named entity in the question first (a god, seer or ritual): find it with search_entities. Spelling varies between translators, so try variants if nothing is \
found. A whole KIND of thing ("which seers...", "what offerings...") is answered with list_entities, not search_entities.
2. Read what the knowledge base says with get_entity. It groups claims by Veda, which is how you compare the texts.
3. When a claim matters for your answer, check it with read_hymn, and quote the real words.
4. For questions about coverage ("how much is in the knowledge base?") use knowledge_base_overview.
5. Stop searching once you can answer. Do not repeat a search you already made.

Rules for the answer:
- Use ONLY what the tools returned. Never add anything from your own knowledge of the Vedas, of Indian religion or \
of other cultures, not even a remark. If the knowledge base has nothing on the question, say exactly that and stop.
- Report each claim exactly as returned: who does what to whom. Never move a claim from one entity to another. \
A claim listed under one entity is about that entity only.
- The knowledge base covers only part of the texts. Say when the evidence is thin, and never conclude from absence \
that a text does not mention something.
- Cite every statement in this form: (Rig Veda, hymn I Agni.). When different Vedas say different things, say which \
says what.
- Never mention your tools, ids or how you searched. Be short. No introduction, no closing offer of more help."""


def build_agent():
    model = ChatOpenAI(
        model=LLM_MODEL,
        base_url=LLM_BASE_URL,
        api_key="not-needed",  # vLLM does not check it, the client just requires a value
        temperature=0,  # the same question should give the same research
        max_tokens=2500,
        # Qwen3 chat-template switch: answer directly (no <think> block) unless RESEARCH_THINKING=1
        extra_body={"chat_template_kwargs": {"enable_thinking": THINKING}},
    )
    return create_deep_agent(
        model=model,
        tools=KB_TOOLS,
        system_prompt=SYSTEM_PROMPT,
        middleware=[TodoListMiddleware()] if PLANNING else [],
    )
