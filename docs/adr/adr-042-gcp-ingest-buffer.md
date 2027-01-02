# ADR-042: Move the cloud ingest buffer from AWS to Google Cloud

**Status:** Accepted (implementation in progress)

## Context

The NAS is the primary system. AWS only keeps a fallback capture path for the Chrome extension: API Gateway `/url_add`, one Lambda function, an S3 bucket for captured text and HTML, and a DynamoDB table of metadata. `lenie-cloud-bridge` on the NAS pulls from it.

The traffic is very small (measured 2026-12-24: 6 Lambda invocations in 30 days, 775 items in the table, about 1 GB in the bucket, which has no lifecycle rule).

## Decision

Rebuild the buffer on Google Cloud:

| AWS | Google Cloud |
|---|---|
| API Gateway with API key | API Gateway with API key (`x-api-key` header) |
| Lambda `url-add` | Cloud Run function |
| S3 | Cloud Storage with a lifecycle rule |
| DynamoDB | Firestore, Native mode |
| SSM Parameter Store | Secret Manager, one JSON secret |
| AWS KMS (Vault auto-unseal) | Cloud KMS, migrated separately and last |

- **Project:** the existing project of the VPN relay ([ADR-023](adr-023-gcloud-vpn-relay-nas-access.md)). The relay VM's service account holds only `roles/dns.admin`, so it cannot read the buffer. Isolation comes from separate service accounts and narrow grants.
- **Region:** `europe-west1`. API Gateway is not offered in `europe-central2`.
- **Domain:** the default `*.gateway.dev` host. A custom domain needs a load balancer that would cost more than the rest of the buffer.
- **IaC:** Infrastructure Manager, in `infra/gcloud/ingest/`. The maintainer wants to learn the service. The relay stays on the Terraform CLI. No resource is managed by both.
- **History:** not moved to Google Cloud. It is archived on the NAS before AWS is cleaned up.

## Consequences

- Two ways of running Terraform exist side by side in `infra/gcloud/`.
- Infrastructure Manager needs its own deployment service account with broad roles.
- The bridge and the extension read and write two clouds during the transition.
- The NAS runs outside Google Cloud, so it authenticates with a service account key stored in Vault.
- Leaving AWS completely is not covered: DNS (Route53), the landing page, the Helm repository, certificates and the organization stay.

## Alternatives considered

- **Terraform CLI**, as the relay uses: simpler and already configured. Rejected for the learning goal.
- **A separate project:** not needed for isolation at this scale.
- **No cloud buffer** (VPN relay plus an offline queue, [ADR-024](adr-024-couchdb-offline-capture-chrome-extension.md)): capture would depend on the NAS being reachable.

Plan and stages: [docs/deployment/aws-to-gcp-ingest-migration.md](../deployment/aws-to-gcp-ingest-migration.md).
