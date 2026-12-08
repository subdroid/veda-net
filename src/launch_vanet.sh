#!/bin/bash
set -euo pipefail

# Get the current directory
DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"


#------------------------------------------------------------------------------------------------------
# Function to create a new tab and execute a command (macOS Terminal)
#------------------------------------------------------------------------------------------------------
create_tab() {
    osascript -e "
        tell application \"Terminal\"
            tell application \"System Events\" to keystroke \"t\" using command down
            delay 0.5
            do script \"cd '$DIR' && $1\" in selected tab of window 1
        end tell"
}
#------------------------------------------------------------------------------------------------------
######################################################################################################
#------------------------------------------------------------------------------------------------------


# ----------------------------------------------------------------------------------------------------
# --- Clean up existing docker containers ---
# ----------------------------------------------------------------------------------------------------
echo "Stopping running Docker containers (if any) and pruning..."
CONTAINER_IDS="$(docker ps -q || true)"
if [ -n "${CONTAINER_IDS}" ]; then
  docker kill ${CONTAINER_IDS} || true
fi
# non-interactive prune
docker system prune -a -f || true
# ----------------------------------------------------------------------------------------------------
######################################################################################################
# ----------------------------------------------------------------------------------------------------


# ----------------------------------------------------------------------------------------------------
# --- Shared network (must exist before any service starts; prune above removes it) ---
# ----------------------------------------------------------------------------------------------------
bash "$DIR/network/create_network.sh"


# ----------------------------------------------------------------------------------------------------
# --- Launch services in new Terminal tabs ---
# ----------------------------------------------------------------------------------------------------
create_tab "bash run_veda_web_app.sh"
create_tab "cd ingest && docker compose up --build"

# vLLM runs natively on the Mac (GPU), not in Docker
create_tab "bash model_serve/serve_vllm.sh"

create_tab "cd chunking && docker compose up --build"

# The ontology agent: built from one instruction, judged on a pilot of hymns
create_tab "cd extraction && docker compose up --build"

# The graph database the knowledge graph is loaded into (Browser at http://localhost:7474)
create_tab "cd graph && docker compose up"

# The research agent (needs vLLM with tool calling, the extraction service and a built graph)
create_tab "cd research && docker compose up --build"
