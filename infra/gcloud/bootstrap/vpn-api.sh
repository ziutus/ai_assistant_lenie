#!/usr/bin/env bash
# One-time setup for ../vpn-api that Infrastructure Manager cannot do for itself. Run after ingest.sh,
# which creates infra-manager@ with the API Gateway and Cloud Run invoker roles.
# Needs `gcloud auth login`. Safe to run again.
set -euo pipefail

P=${1:?usage: vpn-api.sh PROJECT_ID}
SA=infra-manager@$P.iam.gserviceaccount.com
GATEWAY=vpn-relay-gateway@$P.iam.gserviceaccount.com

gcloud services enable apigateway.googleapis.com servicemanagement.googleapis.com \
  servicecontrol.googleapis.com apikeys.googleapis.com --project "$P"

gcloud iam service-accounts describe "$GATEWAY" --project "$P" >/dev/null 2>&1 ||
  gcloud iam service-accounts create vpn-relay-gateway --project "$P" --display-name="VPN relay: API Gateway"
gcloud iam service-accounts add-iam-policy-binding "$GATEWAY" --project "$P" \
  --member="serviceAccount:$SA" --role=roles/iam.serviceAccountUser --format=none
