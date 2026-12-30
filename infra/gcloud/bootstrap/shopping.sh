#!/usr/bin/env bash
# One-time setup for the shopping list on the phone (../shopping). Run after landing.sh, which adds
# Firebase to the project and creates infra-manager@. Needs `gcloud auth login`. Safe to run again.
set -euo pipefail

P=${1:?usage: shopping.sh PROJECT_ID}
SA=infra-manager@$P.iam.gserviceaccount.com

gcloud services enable firestore.googleapis.com firebaserules.googleapis.com identitytoolkit.googleapis.com \
  --project "$P"

for ROLE in roles/datastore.owner roles/firebaserules.admin roles/firebase.admin; do
  gcloud projects add-iam-policy-binding "$P" --member="serviceAccount:$SA" \
    --role="$ROLE" --condition=None --format=none
done

# The NAS writes the list from outside Google Cloud with a key of this account: the `shopping` database only.
NAS=shopping-nas@$P.iam.gserviceaccount.com
gcloud iam service-accounts describe "$NAS" --project "$P" >/dev/null 2>&1 ||
  gcloud iam service-accounts create shopping-nas --project "$P" --display-name="Shopping list: NAS"
gcloud projects add-iam-policy-binding "$P" --member="serviceAccount:$NAS" --role=roles/datastore.user \
  --condition="title=only-shopping-database,expression=resource.name=='projects/$P/databases/shopping'" \
  --format=none
