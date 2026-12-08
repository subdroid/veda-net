#!/bin/bash
# Creates the shared Docker network used by every VANet service (safe to re-run).
set -euo pipefail

NETWORK_NAME="vanet-network"

if docker network inspect "$NETWORK_NAME" >/dev/null 2>&1; then
  echo "Network $NETWORK_NAME already exists."
else
  docker network create "$NETWORK_NAME"
fi
