# Cloud ingest buffer (GCP)

Replacement for the AWS `url_add` buffer: [ADR-042](../../../docs/adr/adr-042-gcp-ingest-buffer.md),
[plan](../../../docs/deployment/aws-to-gcp-ingest-migration.md). So far the content bucket and the Firestore database `ingest` are defined.

Deployed with **Infrastructure Manager** (Terraform 1.16.5), not the Terraform CLI. The VPN relay in
`../terraform/` stays on the CLI; never manage a resource from both.

`../bootstrap/ingest.sh PROJECT_ID` runs once. Every new resource type needs a role for `infra-manager@` added there first.

Install and deploy commands are only in
[docs/deployment/gcloud-ingest-setup.md](../../../docs/deployment/gcloud-ingest-setup.md); update it with every
new resource or role.
