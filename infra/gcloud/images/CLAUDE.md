# Fallback image builds

Used by `infra/docker/nas-deploy.sh` when GHCR does not answer, or with `--cloud-build`
(`infra/docker/cloudbuild.yaml`). Normal images still come from GitHub Actions.

Setup, once per project:

```bash
bash infra/gcloud/bootstrap/images.sh $P
gcloud infra-manager deployments apply projects/$P/locations/europe-west1/deployments/images \
  --service-account=projects/$P/serviceAccounts/infra-manager@$P.iam.gserviceaccount.com \
  --local-source=infra/gcloud/images --input-values=project_id=$P
```

The deploy script takes the project from `LENIE_GCP_PROJECT`, else from `gcloud config`.
The NAS pulls with a short-lived access token of the person deploying; no key is stored.
