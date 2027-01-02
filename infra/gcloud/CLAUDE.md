# Google Cloud Infrastructure

Two purposes: the cloud ingest buffer replacing AWS `url_add` (under construction: bucket, Firestore, `url_add` function behind API Gateway; [ADR-042](../../docs/adr/adr-042-gcp-ingest-buffer.md), see `ingest/`), and the OpenVPN relay from [ADR-023](../../docs/adr/adr-023-gcloud-vpn-relay-nas-access.md), which lets remote clients (Chrome extension, laptop away from home) reach the NAS (`192.168.200.7`) despite the home ISP's CGNAT. See [`terraform/CLAUDE.md`](terraform/CLAUDE.md) for what's actually deployed — **Phase 1 + partial Phase 2, verified end-to-end 2026-08-26**: VM + OpenVPN server, a delegated `gcloud.lenie-ai.eu` Cloud DNS zone that tracks the relay's ephemeral IP across restarts, and a start/stop/status Cloud Function, reachable from a phone through API Gateway ([`vpn-api/`](vpn-api/CLAUDE.md)). Adding client devices (e.g. an Android phone) is documented in `terraform/CLAUDE.md` → "VPN clients"; the plan for a dedicated Android control app is [`docs/deployment/nas/vpn-relay-mobile-control-plan.md`](../../docs/deployment/nas/vpn-relay-mobile-control-plan.md).

This directory previously held an older, unrelated Terraform setup (`cloud-run-shell`, `terraform-server` — a full app-hosting experiment predating the NAS-first architecture) that was removed 2026-07-22 as stale; archived at git tag `archive/infra-gcloud`. The current content is a fresh start, scoped narrowly to the two purposes above — not a revival of that experiment.

## Directory Structure

```
gcloud/
├── CLAUDE.md
├── bootstrap/         # One-time gcloud setup scripts (ingest.sh, ingest-key.sh, images.sh, notify.sh, billing.sh, landing.sh, vpn-api.sh, vpn-api-phone.sh)
├── images/            # Fallback image builds for nas-deploy.sh, Infrastructure Manager
├── notify/            # Push notifications (Workflows -> Pushover), Infrastructure Manager
├── ingest/            # Cloud ingest buffer, Infrastructure Manager — see ingest/CLAUDE.md
├── landing/           # Landing page on Firebase Hosting (production), Infrastructure Manager
├── shopping/          # Shopping list on the phone: Firestore `shopping` + Hosting, Infrastructure Manager
├── terraform/         # VPN relay VM, Cloud DNS, Cloud Function — see terraform/CLAUDE.md
├── vpn-api/           # API Gateway to start/stop the relay from a phone, Infrastructure Manager — see vpn-api/CLAUDE.md
└── functions/
    └── vpn-relay-control/  # Cloud Function source (start/stop/status), zipped by terraform/function.tf
```
