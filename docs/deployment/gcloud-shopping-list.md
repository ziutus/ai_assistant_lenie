# Shopping list on the phone (Google Cloud)

The meal plan stays on the NAS. "Synchronizuj z telefonem" on `/meal-plan/shopping` copies the week's list to
Firestore (database `shopping`); the page `web_shopping/` on Firebase Hosting shows it, works without signal
once opened, and records ticks and own items. The next synchronisation takes them over to the NAS. Nothing is
sent automatically. Only the list leaves the NAS: product names, amounts, ticks.

Access: Google sign-in, one account (Firestore rules, `infra/gcloud/shopping/firestore.rules.tftpl`). The NAS
writes with the key of `ingest-nas@`, the account it reads the ingest buffer with: read-only on `ingest`,
read and write on `shopping`.

Cost: a second database is outside the Firestore free tier (the free one holds the ingest buffer), so reads and
writes are billed; for one person this is cents a month.

## Setup

Needs the project set up for the landing page (Firebase added, `infra-manager@`) and for the ingest buffer
(`ingest-nas@` and its key in Vault, [gcloud-ingest-setup.md](gcloud-ingest-setup.md)). `P` is the project id.

```bash
bash infra/gcloud/bootstrap/shopping.sh $P
gcloud infra-manager deployments apply projects/$P/locations/europe-west1/deployments/shopping \
  --service-account=projects/$P/serviceAccounts/infra-manager@$P.iam.gserviceaccount.com \
  --tf-version-constraint=1.16.5 --local-source=infra/gcloud/shopping \
  --input-values=project_id=$P,owner_email=YOUR_GOOGLE_ACCOUNT
npx firebase-tools@latest deploy --only hosting --config web_shopping/firebase.json --project $P
```

Then, once, in the Firebase console (Authentication):

1. Sign-in method: enable **Google**.
2. Settings, Authorized domains: add `lenie-zakupy.web.app`.

NAS: store the value of `GCP_INGEST_PULL_SERVICE_ACCOUNT_KEY` in the Vault secret also as
`SHOPPING_CLOUD_SERVICE_ACCOUNT_KEY` and restart the backend. No new key is created, because
`constraints/iam.disableServiceAccountKeyCreation` blocks that in the organization. When the `ingest-nas@` key is
replaced, update both values.

In a test slot with its own database the synchronisation is off ([test-slots.md](nas/test-slots.md)).

A different site name (`site_id`) must also be set in `web_shopping/firebase.json`.
