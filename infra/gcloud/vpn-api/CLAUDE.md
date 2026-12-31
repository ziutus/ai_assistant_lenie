# VPN relay control from a phone (GCP)

API Gateway `vpn-relay` in front of the private Cloud Function `vpn-relay-control` (`../terraform/`), so the
relay VM ([ADR-023](../../../docs/adr/adr-023-gcloud-vpn-relay-nas-access.md)) can be started and stopped from a
phone. Deployed with **Infrastructure Manager** (Terraform 1.16.5), not the Terraform CLI. It only reads the
function and grants the gateway's account `run.invoker` on it; the VM and the function are managed in
`../terraform/` alone.

Contract: `POST https://<gateway host>/vpn?action=start|stop|status`, header `x-api-key`, plain-text answer.
The key is restricted to this API and can do nothing else; reaching the NAS still needs an `.ovpn` profile.

The relay stops by itself 6 h after every start (`max_run_duration` in `../terraform/vpn-relay.tf`), whoever
started it. To get more time, stop it and start it again.

## Deploy

```bash
./infra/gcloud/bootstrap/vpn-api.sh PROJECT_ID           # once, after bootstrap/ingest.sh

cd infra/gcloud/vpn-api
P=PROJECT_ID
gcloud infra-manager deployments apply projects/$P/locations/europe-west1/deployments/vpn-api \
  --location=europe-west1 --local-source=. --tf-version-constraint=1.16.5 --input-values=project_id=$P \
  --service-account=projects/$P/serviceAccounts/infra-manager@$P.iam.gserviceaccount.com

../bootstrap/vpn-api-phone.sh PROJECT_ID                 # key + HTTP Shortcuts import file
```

Keep sources flat in this directory: gcloud on Windows uploads a subdirectory as files named `dir\file`.

## Phone

[HTTP Shortcuts](https://play.google.com/store/apps/details?id=ch.rmy.android.http_shortcuts): copy the file
written by `vpn-api-phone.sh` to the phone (cable or another private channel, it contains the key), then in the
app's menu choose "Import / Export" and import from file. Put the shortcuts on the home screen and delete the
file from the phone and the computer.

"VPN status" shows the relay's state in a short message. All three shortcuts also write it, with the time, to the
global variable `vpn_status`; to see it without tapping, add the app's "Variable Widget" (Android widget list)
for that variable and set "VPN status" as its click action. The widget shows the last known state: it does not
poll, so after the 6 h auto-stop it is stale until tapped.
