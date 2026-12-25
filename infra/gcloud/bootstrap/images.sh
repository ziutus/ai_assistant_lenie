#!/usr/bin/env bash
# One-time setup of the fallback image builds (../images) that Infrastructure Manager cannot do for itself.
# Needs `gcloud auth login`. Safe to run again.
set -euo pipefail

P=${1:?usage: images.sh PROJECT_ID}
SA=infra-manager@$P.iam.gserviceaccount.com
BUILD=images-build@$P.iam.gserviceaccount.com
ME=$(gcloud config get-value account 2>/dev/null)

gcloud services enable config.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com --project "$P"

gcloud iam service-accounts describe "$SA" --project "$P" >/dev/null 2>&1 ||
  gcloud iam service-accounts create infra-manager --project "$P" --display-name="Infrastructure Manager"
gcloud iam service-accounts describe "$BUILD" --project "$P" >/dev/null 2>&1 ||
  gcloud iam service-accounts create images-build --project "$P" --display-name="Fallback image builds"

gcloud projects add-iam-policy-binding "$P" --member="serviceAccount:$SA" \
  --role=roles/config.agent --condition=None --format=none
gcloud iam service-accounts add-iam-policy-binding "$SA" --project "$P" \
  --member="user:$ME" --role=roles/iam.serviceAccountUser --format=none
gcloud projects add-iam-policy-binding "$P" --member="serviceAccount:$SA" \
  --role=roles/artifactregistry.admin --condition=None --format=none
gcloud projects add-iam-policy-binding "$P" --member="serviceAccount:$SA" --role=roles/storage.admin \
  --condition="title=only-images-buckets,expression=resource.name.startsWith('projects/_/buckets/$P-images')" \
  --format=none

# Build: write logs and images, read the uploaded source.
for ROLE in roles/logging.logWriter roles/artifactregistry.writer; do
  gcloud projects add-iam-policy-binding "$P" --member="serviceAccount:$BUILD" \
    --role="$ROLE" --condition=None --format=none
done
gcloud projects add-iam-policy-binding "$P" --member="serviceAccount:$BUILD" --role=roles/storage.objectViewer \
  --condition="title=only-images-sources,expression=resource.name.startsWith('projects/_/buckets/$P-images-source')" \
  --format=none
