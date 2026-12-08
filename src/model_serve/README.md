# Model serving

Serves the local model that every agent calls: Qwen3-4B on [vLLM](https://docs.vllm.ai), exposing an
OpenAI-compatible API on `127.0.0.1:8001`. This folder only starts and installs the server; the agents that
use it live in `agents/` (their client is `agents/llm/client.py`) and know it only as a URL
(`LLM_BASE_URL`, default `http://localhost:8001/v1`; containers use `http://host.docker.internal:8001/v1`).
Swapping the model server later changes nothing in the agents.

## Why vLLM runs outside Docker

vLLM's normal GPU path needs CUDA, which Macs don't have, and Docker containers on macOS cannot use the
Mac's GPU. So vLLM runs natively through [vllm-metal](https://pypi.org/project/vllm-metal/) (a vLLM plugin that
uses MLX on Apple Silicon). A container reaches it at `host.docker.internal:8001`.

## Setup (one time)

1. Install vllm-metal into `~/.venv-vllm-metal`:

   ```bash
   bash model_serve/install_vllm_metal.sh
   ```

   This runs the project's official installer, which pipes remote scripts into a shell. It needs Apple
   Silicon, creates a Python 3.12 venv, and does not use `sudo` or edit your shell profile.

2. Start the model server. The first start downloads `Qwen/Qwen3-4B` (about 8 GB) from Hugging Face:

   ```bash
   bash model_serve/serve_vllm.sh
   ```

Check it with `curl localhost:8001/v1/models`.

## Settings the agents depend on

`serve_vllm.sh` starts the server with a **32K-token context** and **tool calling enabled**
(`--enable-auto-tool-choice --tool-call-parser hermes`, the format Qwen3 uses). The research agent needs both.
A server started before that change rejects tool calls: stop it (Ctrl+C) and start it again.

Environment overrides: `MODEL`, `SERVED_NAME` (default `qwen3-4b`), `HOST`, `PORT` (default 8001), `MAX_LEN`, `VENV`.
