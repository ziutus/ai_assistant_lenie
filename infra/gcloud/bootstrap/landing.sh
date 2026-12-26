#!/usr/bin/env bash
# One-time setup of the landing page hosting (../landing) that Infrastructure Manager cannot do for itself.
# Needs `gcloud auth login`. Safe to run again. Adding Firebase to a project cannot be undone.
set -euo pipefail

P=${1:?usage: landing.sh PROJECT_ID}
SA=infra-manager@$P.iam.gserviceaccount.com
ME=$(gcloud config get-value account 2>/dev/null)

gcloud services enable config.googleapis.com cloudbuild.googleapis.com cloudresourcemanager.googleapis.com \
  serviceusage.googleapis.com firebase.googleapis.com firebasehosting.googleapis.com --project "$P"

gcloud iam service-accounts describe "$SA" --project "$P" >/dev/null 2>&1 ||
  gcloud iam service-accounts create infra-manager --project "$P" --display-name="Infrastructure Manager"

for ROLE in roles/config.agent roles/firebase.admin roles/serviceusage.serviceUsageAdmin; do
  gcloud projects add-iam-policy-binding "$P" --member="serviceAccount:$SA" \
    --role="$ROLE" --condition=None --format=none
done
gcloud iam service-accounts add-iam-policy-binding "$SA" --project "$P" \
  --member="user:$ME" --role=roles/iam.serviceAccountUser --format=none
