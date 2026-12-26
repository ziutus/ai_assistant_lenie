# Fallback image builds

Used by `infra/docker/nas-deploy.sh` when GHCR does not answer, or with `--cloud-build`
(`infra/docker/cloudbuild.yaml`). Normal images still come from GitHub Actions.

Setup, once per project:

```bash
bash infra/gcloud/bootstrap/images.sh $P
gcloud infra-manager deployments apply projects/$P/locations/europe-west1/deployments/images \
  --service-account=projects/$P/serviceAccounts/infra-manager@$P.iam.gserviceaccount.com \
  --tf-version-constraint=1.16.5 --local-source=infra/gcloud/images --input-values=project_id=$P
```

Workflow `build-image` builds one image from a pushed commit and reports it through `notify`
(`../notify/`). `images.yml` starts it when the GHCR login or push fails; by hand:

```bash
gcloud workflows execute build-image --location=europe-west1 --project=$P \
  --data='{"service":"backend","commit":"FULL_SHA"}'
```

GitHub Actions needs the repository variables printed by `images.sh`; without them the fallback is skipped.

The deploy script takes the project from `LENIE_GCP_PROJECT`, else from `gcloud config`.
The NAS pulls with a short-lived access token of the person deploying; no key is stored.
