# Landing page hosting

Firebase Hosting site for `web_landing_page/`, serving `www.lenie-ai.eu` (apex redirects to it). DNS records are
kept by hand in Cloudflare, DNS only: apex `A 199.36.158.100` and `TXT hosting-site=lenie-ai`, `www`
`CNAME lenie-ai.web.app`. A release also purges the CDN cache.

The former AWS hosting (`docs/deployment/aws-landing-page.md`) still exists as a rollback: point both names back at
its CloudFront distribution.

Setup, once per project (adding Firebase cannot be undone):

```bash
bash infra/gcloud/bootstrap/landing.sh $P
gcloud infra-manager deployments apply projects/$P/locations/europe-west1/deployments/landing \
  --service-account=projects/$P/serviceAccounts/infra-manager@$P.iam.gserviceaccount.com \
  --tf-version-constraint=1.16.5 --local-source=infra/gcloud/landing --input-values=project_id=$P
```

`.github/workflows/landing.yml` builds and publishes on every push to `main` that touches `web_landing_page/`
(or by hand: `gh workflow run landing.yml`). It signs in through Workload Identity Federation as
`landing-deploy@`, which only `main` may use; it needs the repository variables `GCP_PROJECT_ID` and
`GCP_WIF_PROVIDER`.

Publishing by hand (from `web_landing_page/`):

```bash
npm ci && npm run build
npx firebase-tools@latest deploy --only hosting --project $P
```

Firebase CLI keeps its own login, separate from `gcloud` (`npx firebase-tools@latest login:add`). With more than
one account signed in, pass `--account <project owner>`; the wrong one fails with HTTP 401.
