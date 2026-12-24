# Cloud ingest buffer (GCP)

Replacement for the AWS `url_add` buffer: [ADR-042](../../../docs/adr/adr-042-gcp-ingest-buffer.md),
[plan](../../../docs/deployment/aws-to-gcp-ingest-migration.md). So far: the content bucket, the Firestore database `ingest` the private function `ingest-url-add` and API Gateway `ingest` in front of it (`gateway.tf`,
`openapi.yaml.tftpl`, OpenAPI 2.0). The API key is created outside Terraform by `../bootstrap/ingest-key.sh`.

Deployed with **Infrastructure Manager** (Terraform 1.16.5), not the Terraform CLI. The VPN relay in
`../terraform/` stays on the CLI; never manage a resource from both.

`url_add.py` is the port of the AWS `url-add` Lambda: keep the request contract and item keys in step with it until the
cutover (the NAS bridge reads both:
`backend/library/gcp_ingest_pull_service.py`, a subclass of the AWS pull service that reuses its import rules). Tests: `backend/tests/unit/test_gcp_url_add_function.py`.

Keep sources flat in this directory: gcloud on Windows uploads a subdirectory as files named `dir\file`.

`../bootstrap/ingest.sh PROJECT_ID` runs once. Every new resource type needs a role for `infra-manager@` added there first.

Install and deploy commands are only in
[docs/deployment/gcloud-ingest-setup.md](../../../docs/deployment/gcloud-ingest-setup.md); update it with every
new resource or role.
