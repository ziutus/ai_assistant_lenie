#!/usr/bin/env bash
# Run after the first deployment of ../vpn-api: enables the gateway's own API, creates a key restricted
# to that API and writes the shortcuts "VPN start", "VPN stop" and "VPN status" as an HTTP Shortcuts
# import file.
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

# id, name, action, icon, success output (message|none), success message, script run on success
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
          "responseHandling": { "uiType": "toast", "successOutput": "$5", "successMessage": "$6" },
          "codeOnSuccess": "$7"
        }
EOF
}

# The scripts keep the variable vpn_status up to date (a "Variable Widget" can show it on the home screen).
# One line each and no double quotes: they are put into JSON strings as they are.
TIME="var d = new Date(), t = ' (' + d.getHours() + ':' + ('0' + d.getMinutes()).slice(-2) + ')';"
STATUS="var names = {RUNNING: 'włączona', TERMINATED: 'wyłączona', PROVISIONING: 'startuje', STAGING: 'startuje', STOPPING: 'zatrzymuje się'};"
STATUS="$STATUS var raw = response.body.trim(), state = names[raw] || raw; $TIME"
STATUS="$STATUS showToast('Brama VPN: ' + state); setVariable('vpn_status', 'VPN ' + state + t);"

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
$(shortcut 8b3d1f47-2c5a-4e96-a0d8-7f1b9c4e2a35 "VPN start" start flat_color_play message "Brama VPN startuje. Sama zatrzyma się po 6 godzinach." "$TIME setVariable('vpn_status', 'VPN startuje' + t);"),
$(shortcut c74e9a12-5f38-4b6d-8e21-3a9d0b7f5c48 "VPN stop" stop flat_color_stop message "Brama VPN zatrzymuje się." "$TIME setVariable('vpn_status', 'VPN zatrzymuje się' + t);"),
$(shortcut e19a6c83-7d24-4f0b-b5a7-92c4d81e3f56 "VPN status" status flat_color_eye none "" "$STATUS")
      ]
    }
  ],
  "variables": [{ "id": "a2f7b5d0-34c9-4e18-9a6f-0d5b8c1e7492", "key": "vpn_status", "value": "VPN: jeszcze nie sprawdzono" }]
}
EOF

echo "Shortcuts written to: $OUT"
