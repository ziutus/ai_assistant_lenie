# Cloud ingest buffer (GCP)

Replacement for the AWS `url_add` buffer: [ADR-042](../../../docs/adr/adr-042-gcp-ingest-buffer.md),
[plan](../../../docs/deployment/aws-to-gcp-ingest-migration.md). So far only the content bucket is defined.

Deployed with **Infrastructure Manager** (Terraform 1.16.5), not the Terraform CLI. The VPN relay in
`../terraform/` stays on the CLI; never manage a resource from both.

`bootstrap.sh` runs once. Every new resource type needs a role for `infra-manager@` added there first.

From this directory:

```bash
P=lenie-ai-478308
ARGS="--location=europe-west1 --local-source=. --tf-version-constraint=1.16.5
      --service-account=projects/$P/serviceAccounts/infra-manager@$P.iam.gserviceaccount.com"

# preview (creates nothing)
gcloud infra-manager previews create projects/$P/locations/europe-west1/previews/NAME $ARGS
# apply
gcloud infra-manager deployments apply projects/$P/locations/europe-west1/deployments/ingest $ARGS
```
