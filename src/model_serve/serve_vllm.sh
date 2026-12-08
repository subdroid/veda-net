#!/bin/bash
# Serves Qwen3-4B with vLLM (Apple Silicon, vllm-metal) on an OpenAI-compatible API.
# Runs natively on the Mac, NOT in Docker: containers cannot use the Mac's GPU.
#
# Usage: bash model_serve/serve_vllm.sh
# Override with env vars, e.g. MODEL=... PORT=8001 bash model_serve/serve_vllm.sh
set -euo pipefail

VENV="${VENV:-$HOME/.venv-vllm-metal}"
MODEL="${MODEL:-Qwen/Qwen3-4B}"        # Hugging Face repo id (see README for the MLX alternative)
SERVED_NAME="${SERVED_NAME:-qwen3-4b}"  # the name clients use in the "model" field
HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-8001}"
MAX_LEN="${MAX_LEN:-32768}"  # agents need room for tool descriptions, tool results and history

if [ ! -f "$VENV/bin/activate" ]; then
  echo "vllm-metal venv not found at $VENV. Run: bash model_serve/install_vllm_metal.sh" >&2
  exit 1
fi
source "$VENV/bin/activate"
export PYTHONUNBUFFERED=1  # show logs immediately when output is redirected

echo "Serving $MODEL as '$SERVED_NAME' on http://$HOST:$PORT/v1"
exec vllm serve "$MODEL" \
  --served-model-name "$SERVED_NAME" \
  --host "$HOST" \
  --port "$PORT" \
  --max-model-len "$MAX_LEN" \
  --enable-auto-tool-choice \
  --tool-call-parser hermes  # lets agents call tools; Qwen3 uses the hermes tool-call format
