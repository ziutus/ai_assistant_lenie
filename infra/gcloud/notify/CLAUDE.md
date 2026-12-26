# Push notifications

Workflow `notify` sends a Pushover message; the keys are in Secret Manager
(`pushover-token`, `pushover-user`). Setup, once per project:

```bash
bash infra/gcloud/bootstrap/notify.sh $P   # asks for the two Pushover keys
gcloud infra-manager deployments apply projects/$P/locations/europe-west1/deployments/notify \
  --service-account=projects/$P/serviceAccounts/infra-manager@$P.iam.gserviceaccount.com \
  --tf-version-constraint=1.16.5 --local-source=infra/gcloud/notify --input-values=project_id=$P
gcloud workflows run notify --location=europe-west1 --project=$P --data='{"message":"test"}'
```

`nas-deploy.sh` reports the result of a deploy when `LENIE_NOTIFY_WORKFLOW=notify` is set.
A failed notification only prints a warning. A killed process sends nothing.
