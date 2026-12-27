#!/usr/bin/env bash
# One-time setup of push notifications (../notify) that Infrastructure Manager cannot do for itself.
# Needs `gcloud auth login`. Safe to run again. Secret values are typed in, never passed as arguments.
set -euo pipefail

P=${1:?usage: notify.sh PROJECT_ID}
SA=infra-manager@$P.iam.gserviceaccount.com
RUN=notify-workflow@$P.iam.gserviceaccount.com
ME=$(gcloud config get-value account 2>/dev/null)

gcloud services enable config.googleapis.com cloudbuild.googleapis.com workflows.googleapis.com \
  workflowexecutions.googleapis.com secretmanager.googleapis.com --project "$P"

gcloud iam service-accounts describe "$SA" --project "$P" >/dev/null 2>&1 ||
  gcloud iam service-accounts create infra-manager --project "$P" --display-name="Infrastructure Manager"
gcloud iam service-accounts describe "$RUN" --project "$P" >/dev/null 2>&1 ||
  gcloud iam service-accounts create notify-workflow --project "$P" --display-name="Push notifications"

for ROLE in roles/config.agent roles/workflows.admin; do
  gcloud projects add-iam-policy-binding "$P" --member="serviceAccount:$SA" \
    --role="$ROLE" --condition=None --format=none
done
gcloud iam service-accounts add-iam-policy-binding "$SA" --project "$P" \
  --member="user:$ME" --role=roles/iam.serviceAccountUser --format=none
gcloud iam service-accounts add-iam-policy-binding "$RUN" --project "$P" \
  --member="serviceAccount:$SA" --role=roles/iam.serviceAccountUser --format=none

for NAME in pushover-token pushover-user; do
  if ! gcloud secrets describe "$NAME" --project "$P" >/dev/null 2>&1; then
    if [ ! -t 0 ]; then echo "No terminal: run this script yourself to set $NAME."; continue; fi
    read -rsp "Value of $NAME: " VALUE
    echo
    printf '%s' "$VALUE" | gcloud secrets create "$NAME" --project "$P" --data-file=-
  fi
  gcloud secrets add-iam-policy-binding "$NAME" --project "$P" --member="serviceAccount:$RUN" \
    --role=roles/secretmanager.secretAccessor --format=none
done
