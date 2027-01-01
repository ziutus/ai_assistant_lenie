#!/usr/bin/env bash
# Run after the first deployment of ../ingest: enables the gateway's own API and creates the client key,
# restricted to that API. The key is never printed. Safe to run again.
set -euo pipefail

P=${1:?usage: ingest-key.sh PROJECT_ID}
NAME=ingest-extension

SERVICE=$(gcloud api-gateway apis describe ingest --project "$P" --format='value(managedService)')
gcloud services enable "$SERVICE" --project "$P"

KEY=$(gcloud services api-keys list --project "$P" --filter="displayName=$NAME" --format='value(name)')
if [ -z "$KEY" ]; then
  # The command's output contains the key.
  gcloud services api-keys create --project "$P" --display-name="$NAME" --api-target=service="$SERVICE" >/dev/null 2>&1 ||
    { echo "Creating the API key failed; run 'gcloud services api-keys create' by hand to see why." >&2; exit 1; }
  KEY=$(gcloud services api-keys list --project "$P" --filter="displayName=$NAME" --format='value(name)')
fi

echo "Key '$NAME' is ready. Show it with:"
echo "  gcloud services api-keys get-key-string $KEY --format='value(keyString)'"
