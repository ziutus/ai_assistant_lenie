#!/usr/bin/env bash
# Run after the first deployment of ../vpn-api: enables the gateway's own API, creates a key restricted
# to that API and writes the shortcuts "VPN start" and "VPN stop" as an HTTP Shortcuts import file.
# The file holds the key: move it to the phone privately and delete it. The key is never printed.
# Safe to run again. To rotate the key, delete it first (`gcloud services api-keys delete`).
set -euo pipefail

P=${1:?usage: vpn-api-phone.sh PROJECT_ID [OUTPUT_FILE]}
OUT=${2:-$HOME/Downloads/lenie-vpn-shortcuts.json}
NAME=vpn-relay-phone

# gcloud on Windows ends lines with CR, which would end up inside the file.
value() { gcloud "$@" | tr -d '\r'; }

SERVICE=$(value api-gateway apis describe vpn-relay --project "$P" --format='value(managedService)')
gcloud services enable "$SERVICE" --project "$P"

key_name() { value services api-keys list --project "$P" --filter="displayName=$NAME" --format='value(name)'; }
KEY=$(key_name)
if [ -z "$KEY" ]; then
  # The command's output contains the key.
  gcloud services api-keys create --project "$P" --display-name="$NAME" --api-target=service="$SERVICE" >/dev/null 2>&1 ||
    { echo "Creating the API key failed; run 'gcloud services api-keys create' by hand to see why." >&2; exit 1; }
  KEY=$(key_name)
fi

HOST=$(value api-gateway gateways describe vpn-relay --project "$P" --location europe-west1 --format='value(defaultHostname)')
SECRET=$(value services api-keys get-key-string "$KEY" --format='value(keyString)')
[ -n "$HOST" ] && [ -n "$SECRET" ] || { echo "Gateway address or key is empty." >&2; exit 1; }

# id, name, action, icon, message shown on success
shortcut() {
  cat <<EOF
        {
          "id": "$1",
          "name": "$2",
          "iconName": "$4",
          "method": "POST",
          "url": "https://$HOST/vpn?action=$3",
          "headers": [{ "key": "x-api-key", "value": "$SECRET" }],
          "timeout": 60000,
          "responseHandling": { "uiType": "toast", "successOutput": "message", "successMessage": "$5" }
        }
EOF
}

# The IDs are fixed, so importing the file again updates the shortcuts instead of duplicating them.
# version/compatibilityVersion: ImportExport.kt of HTTP Shortcuts.
cat >"$OUT" <<EOF
{
  "version": 92,
  "compatibilityVersion": 90,
  "categories": [
    {
      "id": "5f0c2a9e-6d1b-4c3f-9b7a-1e8d4f2a6c10",
      "name": "Lenie VPN",
      "shortcuts": [
$(shortcut 8b3d1f47-2c5a-4e96-a0d8-7f1b9c4e2a35 "VPN start" start flat_color_play "Brama VPN startuje. Sama zatrzyma się po 6 godzinach."),
$(shortcut c74e9a12-5f38-4b6d-8e21-3a9d0b7f5c48 "VPN stop" stop flat_color_stop "Brama VPN zatrzymuje się.")
      ]
    }
  ]
}
EOF

echo "Shortcuts written to: $OUT"
