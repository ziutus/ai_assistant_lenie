# Shopping list on the phone (Google Cloud)

The meal plan stays on the NAS. "Synchronizuj z telefonem" on `/meal-plan/shopping` copies the week's list to
Firestore (database `shopping`); the page `web_shopping/` on Firebase Hosting shows it, works without signal
once opened, and records ticks and own items. The next synchronisation takes them over to the NAS. Nothing is
sent automatically. Only the list leaves the NAS: product names, amounts, ticks.

Access: Google sign-in, one account (Firestore rules, `infra/gcloud/shopping/firestore.rules.tftpl`). The NAS
writes with the key of `shopping-nas@`, limited to that database.

Cost: a second database is outside the Firestore free tier (the free one holds the ingest buffer), so reads and
writes are billed; for one person this is cents a month.

## Setup

Needs the project set up for the landing page (Firebase added, `infra-manager@`). `P` is the project id.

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

NAS: create a key of `shopping-nas@`, store it base64-encoded in the Vault secret as
`SHOPPING_CLOUD_SERVICE_ACCOUNT_KEY`, delete the local file and restart the backend.

```bash
gcloud iam service-accounts keys create shopping-nas.json --iam-account=shopping-nas@$P.iam.gserviceaccount.com
```

`constraints/iam.disableServiceAccountKeyCreation` blocks this by default in the organization; the temporary
project-level exception is described in [gcloud-ingest-setup.md](gcloud-ingest-setup.md).

A different site name (`site_id`) must also be set in `web_shopping/firebase.json`.
