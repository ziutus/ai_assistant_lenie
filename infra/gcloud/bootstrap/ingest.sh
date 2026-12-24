#!/usr/bin/env bash
# One-time setup of the ingest buffer (../ingest) that Infrastructure Manager cannot do for itself.
# Needs `gcloud auth login`. Safe to run again.
set -euo pipefail

P=${1:?usage: ingest.sh PROJECT_ID}
SA=infra-manager@$P.iam.gserviceaccount.com
ME=$(gcloud config get-value account 2>/dev/null)

gcloud services enable config.googleapis.com cloudbuild.googleapis.com firestore.googleapis.com --project "$P"

gcloud iam service-accounts describe "$SA" --project "$P" >/dev/null 2>&1 ||
  gcloud iam service-accounts create infra-manager --project "$P" \
    --display-name="Infrastructure Manager (ingest buffer)"

gcloud projects add-iam-policy-binding "$P" --member="serviceAccount:$SA" \
  --role=roles/config.agent --condition=None --format=none
gcloud iam service-accounts add-iam-policy-binding "$SA" --project "$P" \
  --member="user:$ME" --role=roles/iam.serviceAccountUser --format=none
# Buckets of the buffer only: the relay's Terraform state bucket stays out of reach.
gcloud projects add-iam-policy-binding "$P" --member="serviceAccount:$SA" --role=roles/storage.admin \
  --condition="title=only-ingest-buckets,expression=resource.name.startsWith('projects/_/buckets/$P-ingest')" \
  --format=none
# Firestore database. The role is project-wide: there is no database yet to narrow it to.
gcloud projects add-iam-policy-binding "$P" --member="serviceAccount:$SA" \
  --role=roles/datastore.owner --condition=None --format=none
