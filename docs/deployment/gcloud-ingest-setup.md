# Instalacja bufora zapisu w Google Cloud

Dla osoby, która chce uruchomić bufor wtyczki Chrome we **własnym** projekcie Google Cloud. Tło: [ADR-042](../adr/adr-042-gcp-ingest-buffer.md), [plan](aws-to-gcp-ingest-migration.md).

**Stan: w budowie.** Konfiguracja tworzy bucket na przechwycone treści, bazę Firestore `ingest`, prywatną funkcję `ingest-url-add` i przed nią API Gateway z kluczem w nagłówku `x-api-key`. NAS pobiera wpisy jobem `gcp_ingest_pull` po ustawieniu klucza z punktu 7.

## Wymagania

- Projekt Google Cloud z włączonym rozliczaniem.
- Konto z prawem włączania API, tworzenia kont serwisowych i nadawania ról w tym projekcie (np. Owner).
- `gcloud` CLI i powłoka bash (na Windows: Git Bash). Terraform na komputerze nie jest potrzebny, uruchamia go Infrastructure Manager.

Koszt: opłata Infrastructure Managera za zasoby zaczyna się powyżej 500 zasobów miesięcznie; osobno liczone są Cloud Build, Cloud Storage, Artifact Registry i wywołania funkcji (przy ruchu jednej osoby w darmowych limitach lub blisko nich).

## 1. Logowanie

```bash
gcloud auth login
```

## 2. Bootstrap (raz)

```bash
./infra/gcloud/bootstrap/ingest.sh TWOJ_PROJECT_ID [REGION]
```

`REGION` (domyślnie `europe-west1`) musi być ten sam co w `--input-values`.

Skrypt:

1. włącza API Infrastructure Managera, Cloud Build, Firestore, Cloud Run functions, Cloud Run, Artifact Registry, API Gateway, Service Management, Service Control i API Keys,
2. tworzy konto `infra-manager@TWOJ_PROJECT_ID.iam.gserviceaccount.com`, na którym wykonuje się Terraform,
3. nadaje mu rolę `roles/config.agent`,
4. daje Twojemu kontu prawo zlecania wdrożeń na tym koncie,
5. nadaje mu `roles/storage.admin` ograniczone do bucketów o nazwie `TWOJ_PROJECT_ID-ingest*`,
6. nadaje mu `roles/datastore.owner` (Firestore, na cały projekt) i `roles/cloudfunctions.developer`,
7. tworzy konta funkcji `ingest-function@` i jej budowania `ingest-build@`; `infra-manager@` może się nimi posługiwać,
8. nadaje `ingest-function@` rolę `roles/datastore.user` tylko na bazie `ingest` (prawo zapisu plików dodaje Terraform na samym buckecie),
9. nadaje `ingest-build@` role `roles/logging.logWriter`, `roles/artifactregistry.writer` i `roles/storage.objectViewer` na bucketach ze źródłami funkcji,
10. tworzy konto gatewaya `ingest-gateway@` (też dostępne dla `infra-manager@`), nadaje `infra-manager@` rolę `roles/apigateway.admin` i własną rolę `ingestRunInvoker` (odczyt i zmiana polityk IAM usług Cloud Run, na cały projekt), żeby Terraform mógł pozwolić gatewayowi wywoływać funkcję,
11. tworzy konto `ingest-nas@`, którym NAS czyta bufor: `roles/datastore.viewer` tylko na bazie `ingest` (prawo odczytu plików dodaje Terraform na buckecie).

## 3. Preview

W katalogu `infra/gcloud/ingest`:

```bash
cd infra/gcloud/ingest
P=TWOJ_PROJECT_ID
ARGS="--location=europe-west1 --local-source=. --tf-version-constraint=1.16.5
      --input-values=project_id=$P
      --service-account=projects/$P/serviceAccounts/infra-manager@$P.iam.gserviceaccount.com"

D=projects/$P/locations/europe-west1/deployments/ingest

gcloud infra-manager previews create projects/$P/locations/europe-west1/previews/ingest-1 --deployment=$D $ARGS
```

Bez `--deployment` plan liczony jest od pustego stanu i pokazuje także zasoby, które już istnieją. Przy pierwszej instalacji pomiń tę opcję.

Preview niczego nie tworzy. Plan i logi: Cloud Console → Infrastructure Manager → Previews. Uprawnień do tworzenia zasobów preview nie sprawdza. Kolejny preview wymaga nowej nazwy.

## 4. Wdrożenie

```bash
gcloud infra-manager deployments apply projects/$P/locations/europe-west1/deployments/ingest $ARGS
```

To samo polecenie po zmianie konfiguracji tworzy nową rewizję wdrożenia. Stan: Cloud Console → Infrastructure Manager → Deployments → `ingest`.

Usunięty obiekt Cloud Storage trzyma jeszcze przez 7 dni (domyślny soft delete).

Baza `ingest` ma ochronę przed usunięciem. Darmowy limit Firestore obejmuje jedną bazę na projekt: jeśli masz już inną, ta będzie płatna (przy ruchu jednej osoby to ułamki centa).

## 5. Klucz API (raz, po pierwszym wdrożeniu)

```bash
./infra/gcloud/bootstrap/ingest-key.sh TWOJ_PROJECT_ID
```

Włącza w projekcie API samego gatewaya i tworzy klucz `ingest-extension` ograniczony do niego. Klucza nie wypisuje ani nie zapisuje w stanie Terraforma; podaje polecenie, którym go odczytać. Włączenie działa po kilku minutach.

## 6. Sprawdzenie

```bash
URL=https://$(gcloud api-gateway gateways describe ingest --location=europe-west1 --project=$P --format='value(defaultHostname)')/url_add
curl -i -X POST "$URL" -H "x-api-key: $KLUCZ" -H 'Content-Type: application/json' -d '{"type":"link"}'
```

`KLUCZ` to wartość z polecenia podanego przez `ingest-key.sh`. Oczekiwana odpowiedź to `400` z komunikatem o brakującym `url`; bez klucza `401`, a ze złym `400` z `API key not valid`. To żądanie niczego nie zapisuje.

## 7. Pobieranie na NAS

NAS czyta bufor kluczem konta `ingest-nas@`, które w buforze niczego nie może zmienić. Tym samym kluczem NAS zapisuje [listę zakupów na telefon](gcloud-shopping-list.md) (baza `shopping`), więc przy wymianie klucza zaktualizuj też `SHOPPING_CLOUD_SERVICE_ACCOUNT_KEY`. Klucz nie trafia do repozytorium ani do stanu Terraforma. W bashu:

```bash
P=TWOJ_PROJECT_ID
gcloud iam service-accounts keys create ingest-nas.json --iam-account=ingest-nas@$P.iam.gserviceaccount.com
base64 -w0 ingest-nas.json
```

Wynik zapisz w konfiguracji backendu jako `GCP_INGEST_PULL_SERVICE_ACCOUNT_KEY` (przy Vault: `python scripts/env_to_vault.py vault set --env <env> GCP_INGEST_PULL_SERVICE_ACCOUNT_KEY <wartość>`), a plik `ingest-nas.json` usuń. Bez tej zmiennej job kończy się wynikiem `configured: false` i nic nie robi.

**Gdy tworzenie klucza kończy się błędem `constraints/iam.disableServiceAccountKeyCreation`** (projekt w organizacji Google ma tę politykę domyślnie), zrób wyjątek tylko dla tego projektu i tylko na czas tworzenia klucza. Zmiana polityk wymaga roli `roles/orgpolicy.policyAdmin` na organizacji (`organizationAdmin` i `owner` jej nie mają):

```bash
ORG=$(gcloud projects get-ancestors $P --format='value(id)' | tail -1)
ME=$(gcloud config get-value account)
gcloud organizations add-iam-policy-binding $ORG --member=user:$ME --role=roles/orgpolicy.policyAdmin --condition=None
printf 'name: projects/%s/policies/iam.disableServiceAccountKeyCreation\nspec:\n  rules:\n  - enforce: false\n' $P > policy.yaml
gcloud org-policies set-policy policy.yaml
# po kilku minutach utwórz klucz poleceniem wyżej, a potem przywróć stan:
gcloud org-policies delete iam.disableServiceAccountKeyCreation --project=$P
gcloud organizations remove-iam-policy-binding $ORG --member=user:$ME --role=roles/orgpolicy.policyAdmin --condition=None
```

Istniejący klucz działa po przywróceniu blokady. `delete` usuwa całą politykę projektu: jeśli miał już własną, przywróć ją zamiast usuwać.

Potem:

- jeśli kontener `lenie-cloud-bridge` działał już przed zapisaniem klucza, uruchom go ponownie (konfigurację czyta przy starcie),
- wdróż backend razem z plikiem Compose (`nas-deploy.sh backend --sync-compose`): kontener `lenie-cloud-bridge` musi obsługiwać typ `gcp_ingest_pull`, a migracja `a7f3c9d1e5b2` dodaje typ i harmonogram (05:10 i 17:10),
- uruchom job ręcznie na stronie `/jobs` („Uruchom gcp_ingest_pull”) i sprawdź wynik.

Pierwszy przebieg pobiera cały bufor, następne od ostatniego udanego (zakładka `GCP_INGEST_PULL_OVERLAP_SECONDS`, domyślnie 300 s). Wpis o znanym UUID jest pomijany.

## Ustawienia

Zmienne z `variables.tf` przekazuje się w `--input-values`, po przecinku:

| Zmienna | Domyślnie | Znaczenie |
|---|---|---|
| `project_id` | brak, wymagana | Twój projekt |
| `region` | `europe-west1` | region zasobów; API Gateway nie jest dostępny we wszystkich |
| `content_retention_days` | `90` | po ilu dniach pliki są usuwane |
