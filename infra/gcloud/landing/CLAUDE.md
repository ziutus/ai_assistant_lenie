# Landing page hosting

Firebase Hosting site for `web_landing_page/`. Under test: `www.lenie-ai.eu` is still served by
AWS S3 + CloudFront (`docs/deployment/aws-landing-page.md`); no custom domain is attached here yet.

Setup, once per project (adding Firebase cannot be undone):

```bash
bash infra/gcloud/bootstrap/landing.sh $P
gcloud infra-manager deployments apply projects/$P/locations/europe-west1/deployments/landing \
  --service-account=projects/$P/serviceAccounts/infra-manager@$P.iam.gserviceaccount.com \
  --tf-version-constraint=1.16.5 --local-source=infra/gcloud/landing --input-values=project_id=$P
```

Publishing the files (from `web_landing_page/`):

```bash
npm ci && npm run build
npx firebase-tools@latest deploy --only hosting --project $P
```

Firebase CLI keeps its own login, separate from `gcloud` (`npx firebase-tools@latest login:add`). With more than
one account signed in, pass `--account <project owner>`; the wrong one fails with HTTP 401.
