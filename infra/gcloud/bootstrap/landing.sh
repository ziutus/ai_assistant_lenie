#!/usr/bin/env bash
# One-time setup of the landing page hosting (../landing) that Infrastructure Manager cannot do for itself.
# Needs `gcloud auth login`. Safe to run again. Adding Firebase to a project cannot be undone.
set -euo pipefail

P=${1:?usage: landing.sh PROJECT_ID}
SA=infra-manager@$P.iam.gserviceaccount.com
ME=$(gcloud config get-value account 2>/dev/null)

gcloud services enable config.googleapis.com cloudbuild.googleapis.com cloudresourcemanager.googleapis.com \
  serviceusage.googleapis.com firebase.googleapis.com firebasehosting.googleapis.com \
  iamcredentials.googleapis.com sts.googleapis.com --project "$P"

gcloud iam service-accounts describe "$SA" --project "$P" >/dev/null 2>&1 ||
  gcloud iam service-accounts create infra-manager --project "$P" --display-name="Infrastructure Manager"

for ROLE in roles/config.agent roles/firebase.admin roles/serviceusage.serviceUsageAdmin; do
  gcloud projects add-iam-policy-binding "$P" --member="serviceAccount:$SA" \
    --role="$ROLE" --condition=None --format=none
done
gcloud iam service-accounts add-iam-policy-binding "$SA" --project "$P" \
  --member="user:$ME" --role=roles/iam.serviceAccountUser --format=none

# GitHub Actions publishes the files (.github/workflows/landing.yml), without a stored key.
# The pool and provider come from images.sh. Only the main branch may act as this account.
DEPLOY=landing-deploy@$P.iam.gserviceaccount.com
REPO=ziutus/ai_assistant_lenie
NUMBER=$(gcloud projects describe "$P" --format='value(projectNumber)')
gcloud iam service-accounts describe "$DEPLOY" --project "$P" >/dev/null 2>&1 ||
  gcloud iam service-accounts create landing-deploy --project "$P" --display-name="GitHub Actions: landing page"
for ROLE in roles/firebasehosting.admin roles/serviceusage.serviceUsageConsumer; do
  gcloud projects add-iam-policy-binding "$P" --member="serviceAccount:$DEPLOY" \
    --role="$ROLE" --condition=None --format=none
done
gcloud iam service-accounts add-iam-policy-binding "$DEPLOY" --project "$P" --role=roles/iam.workloadIdentityUser \
  --member="principal://iam.googleapis.com/projects/$NUMBER/locations/global/workloadIdentityPools/github/subject/repo:$REPO:ref:refs/heads/main" \
  --format=none
