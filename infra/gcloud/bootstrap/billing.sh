#!/usr/bin/env bash
# One-time access for the Google Cloud costs page (/cloud-costs/gcp). Run after the billing export exists
# (docs/deployment/gcloud-cost-monitoring.md). Needs `gcloud auth login`. Safe to run again.
# The NAS reads the export with the key it already has for the ingest buffer (account created by ingest.sh):
# the organization blocks new service account keys. This adds read access to the `cloud_billing` dataset and
# the right to run queries in the project.
set -euo pipefail

P=${1:?usage: billing.sh PROJECT_ID}
NAS=ingest-nas@$P.iam.gserviceaccount.com

gcloud projects add-iam-policy-binding "$P" --member="serviceAccount:$NAS" --role=roles/bigquery.jobUser \
  --condition=None --format=none
bq query --project_id="$P" --location=EU --use_legacy_sql=false \
  "GRANT \`roles/bigquery.dataViewer\` ON SCHEMA \`$P.cloud_billing\` TO 'serviceAccount:$NAS'"

echo "Set in the backend configuration:"
echo "  GCP_BILLING_TABLE=$P.cloud_billing.<the gcp_billing_export_v1_... table>"
echo "  GCP_BILLING_SERVICE_ACCOUNT_KEY=<the value of GCP_INGEST_PULL_SERVICE_ACCOUNT_KEY>"
