#!/bin/bash
# One-time install of vLLM for Apple Silicon (vllm-metal) into ~/.venv-vllm-metal.
# This runs the project's official installer, which pipes remote scripts into a shell
# (see agents/README.md for what it does). Read it first if you want to be careful.
set -euo pipefail

curl -fsSL https://raw.githubusercontent.com/vllm-project/vllm-metal/main/install.sh | bash
