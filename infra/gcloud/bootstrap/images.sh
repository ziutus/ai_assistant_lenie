#!/usr/bin/env bash
# One-time setup of the fallback image builds (../images) that Infrastructure Manager cannot do for itself.
# Needs `gcloud auth login`. Safe to run again.
set -euo pipefail

P=${1:?usage: images.sh PROJECT_ID}
SA=infra-manager@$P.iam.gserviceaccount.com
BUILD=images-build@$P.iam.gserviceaccount.com
ME=$(gcloud config get-value account 2>/dev/null)

gcloud services enable config.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
  workflows.googleapis.com workflowexecutions.googleapis.com iamcredentials.googleapis.com sts.googleapis.com --project "$P"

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

# Workflow `build-image`: starts builds as images-build@ and calls the `notify` workflow.
WF=images-workflow@$P.iam.gserviceaccount.com
gcloud iam service-accounts describe "$WF" --project "$P" >/dev/null 2>&1 ||
  gcloud iam service-accounts create images-workflow --project "$P" --display-name="Workflow build-image"
for ROLE in roles/cloudbuild.builds.editor roles/workflows.invoker roles/logging.logWriter; do
  gcloud projects add-iam-policy-binding "$P" --member="serviceAccount:$WF" \
    --role="$ROLE" --condition=None --format=none
done
gcloud iam service-accounts add-iam-policy-binding "$BUILD" --project "$P" \
  --member="serviceAccount:$WF" --role=roles/iam.serviceAccountUser --format=none
gcloud projects add-iam-policy-binding "$P" --member="serviceAccount:$SA" \
  --role=roles/workflows.admin --condition=None --format=none
gcloud iam service-accounts add-iam-policy-binding "$WF" --project "$P" \
  --member="serviceAccount:$SA" --role=roles/iam.serviceAccountUser --format=none

# GitHub Actions of this repository may start workflows, without a stored key (Workload Identity Federation).
REPO=ziutus/ai_assistant_lenie
GH=images-github@$P.iam.gserviceaccount.com
NUMBER=$(gcloud projects describe "$P" --format='value(projectNumber)')
gcloud iam service-accounts describe "$GH" --project "$P" >/dev/null 2>&1 ||
  gcloud iam service-accounts create images-github --project "$P" --display-name="GitHub Actions: build-image"
gcloud projects add-iam-policy-binding "$P" --member="serviceAccount:$GH" \
  --role=roles/workflows.invoker --condition=None --format=none
gcloud iam workload-identity-pools describe github --project "$P" --location=global >/dev/null 2>&1 ||
  gcloud iam workload-identity-pools create github --project "$P" --location=global
gcloud iam workload-identity-pools providers describe lenie --project "$P" --location=global \
  --workload-identity-pool=github >/dev/null 2>&1 ||
  gcloud iam workload-identity-pools providers create-oidc lenie --project "$P" --location=global \
    --workload-identity-pool=github --issuer-uri=https://token.actions.githubusercontent.com \
    --attribute-mapping=google.subject=assertion.sub,attribute.repository=assertion.repository \
    --attribute-condition="assertion.repository=='$REPO'"
gcloud iam service-accounts add-iam-policy-binding "$GH" --project "$P" --role=roles/iam.workloadIdentityUser \
  --member="principalSet://iam.googleapis.com/projects/$NUMBER/locations/global/workloadIdentityPools/github/attribute.repository/$REPO" \
  --format=none

echo "GitHub repository variables:"
echo "  gh variable set GCP_PROJECT_ID --body $P"
echo "  gh variable set GCP_WIF_PROVIDER --body projects/$NUMBER/locations/global/workloadIdentityPools/github/providers/lenie"
