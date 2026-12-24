#!/usr/bin/env bash
# One-time setup of the ingest buffer (../ingest) that Infrastructure Manager cannot do for itself.
# Needs `gcloud auth login`. Safe to run again.
set -euo pipefail

P=${1:?usage: ingest.sh PROJECT_ID [REGION]}
REGION=${2:-europe-west1}
SA=infra-manager@$P.iam.gserviceaccount.com
ME=$(gcloud config get-value account 2>/dev/null)

gcloud services enable config.googleapis.com cloudbuild.googleapis.com firestore.googleapis.com \
  cloudfunctions.googleapis.com run.googleapis.com artifactregistry.googleapis.com \
  apigateway.googleapis.com servicemanagement.googleapis.com servicecontrol.googleapis.com apikeys.googleapis.com \
  --project "$P"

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

# url_add function: the accounts it runs and is built as. Their project roles are granted here,
# so infra-manager@ never gets the right to change the project's IAM policy.
NUMBER=$(gcloud projects describe "$P" --format='value(projectNumber)')
for NAME in ingest-function ingest-build ingest-gateway; do
  gcloud iam service-accounts describe "$NAME@$P.iam.gserviceaccount.com" --project "$P" >/dev/null 2>&1 ||
    gcloud iam service-accounts create "$NAME" --project "$P" --display-name="Ingest buffer: ${NAME#ingest-}"
  gcloud iam service-accounts add-iam-policy-binding "$NAME@$P.iam.gserviceaccount.com" --project "$P" \
    --member="serviceAccount:$SA" --role=roles/iam.serviceAccountUser --format=none
done
gcloud projects add-iam-policy-binding "$P" --member="serviceAccount:$SA" \
  --role=roles/cloudfunctions.developer --condition=None --format=none

# Runtime: the ingest database only. Access to the content bucket is granted by Terraform.
gcloud projects add-iam-policy-binding "$P" --member="serviceAccount:ingest-function@$P.iam.gserviceaccount.com" \
  --role=roles/datastore.user \
  --condition="title=only-ingest-database,expression=resource.name=='projects/$P/databases/ingest'" --format=none

# Build: write logs and the image, read the uploaded source.
for ROLE in roles/logging.logWriter roles/artifactregistry.writer; do
  gcloud projects add-iam-policy-binding "$P" --member="serviceAccount:ingest-build@$P.iam.gserviceaccount.com" \
    --role="$ROLE" --condition=None --format=none
done
gcloud projects add-iam-policy-binding "$P" --member="serviceAccount:ingest-build@$P.iam.gserviceaccount.com" \
  --role=roles/storage.objectViewer \
  --condition="title=only-function-sources,expression=resource.name.startsWith('projects/_/buckets/gcf-v2-sources-$NUMBER-$REGION') || resource.name.startsWith('projects/_/buckets/$P-ingest-source')" \
  --format=none

# The NAS reads the buffer from outside Google Cloud, with a key of this read-only account.
# Its access to the content bucket is granted by Terraform.
NAS=ingest-nas@$P.iam.gserviceaccount.com
gcloud iam service-accounts describe "$NAS" --project "$P" >/dev/null 2>&1 ||
  gcloud iam service-accounts create ingest-nas --project "$P" --display-name="Ingest buffer: NAS reader"
gcloud projects add-iam-policy-binding "$P" --member="serviceAccount:$NAS" --role=roles/datastore.viewer \
  --condition="title=only-ingest-database,expression=resource.name=='projects/$P/databases/ingest'" --format=none

# API Gateway.
gcloud projects add-iam-policy-binding "$P" --member="serviceAccount:$SA" \
  --role=roles/apigateway.admin --condition=None --format=none
# Letting the gateway call the function takes the right to set a Cloud Run service's IAM policy.
# roles/run.admin would give far more, so a role with just that.
gcloud iam roles describe ingestRunInvoker --project "$P" >/dev/null 2>&1 ||
  gcloud iam roles create ingestRunInvoker --project "$P" --title="Ingest: grant Cloud Run invoker" \
    --permissions=run.services.getIamPolicy,run.services.setIamPolicy --stage=GA >/dev/null
gcloud projects add-iam-policy-binding "$P" --member="serviceAccount:$SA" \
  --role="projects/$P/roles/ingestRunInvoker" --condition=None --format=none
