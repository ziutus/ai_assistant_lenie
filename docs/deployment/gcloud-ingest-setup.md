# Instalacja bufora zapisu w Google Cloud

Dla osoby, która chce uruchomić bufor wtyczki Chrome we **własnym** projekcie Google Cloud. Tło: [ADR-042](../adr/adr-042-gcp-ingest-buffer.md), [plan](aws-to-gcp-ingest-migration.md).

**Stan: w budowie.** Konfiguracja tworzy bucket na przechwycone treści, bazę Firestore `ingest` i funkcję `ingest-url-add`. Wtyczka jeszcze nie ma z czego korzystać: funkcja jest prywatna, brakuje API Gateway z kluczem.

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

1. włącza API Infrastructure Managera, Cloud Build, Firestore, Cloud Run functions, Cloud Run i Artifact Registry,
2. tworzy konto `infra-manager@TWOJ_PROJECT_ID.iam.gserviceaccount.com`, na którym wykonuje się Terraform,
3. nadaje mu rolę `roles/config.agent`,
4. daje Twojemu kontu prawo zlecania wdrożeń na tym koncie,
5. nadaje mu `roles/storage.admin` ograniczone do bucketów o nazwie `TWOJ_PROJECT_ID-ingest*`,
6. nadaje mu `roles/datastore.owner` (Firestore, na cały projekt) i `roles/cloudfunctions.developer`,
7. tworzy konta funkcji `ingest-function@` i jej budowania `ingest-build@`; `infra-manager@` może się nimi posługiwać,
8. nadaje `ingest-function@` rolę `roles/datastore.user` tylko na bazie `ingest` (prawo zapisu plików dodaje Terraform na samym buckecie),
9. nadaje `ingest-build@` role `roles/logging.logWriter`, `roles/artifactregistry.writer` i `roles/storage.objectViewer` na bucketach ze źródłami funkcji.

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

## 5. Sprawdzenie

```bash
URI=$(gcloud functions describe ingest-url-add --gen2 --region=europe-west1 --project=$P --format='value(serviceConfig.uri)')
curl -i -X POST "$URI" -H "Authorization: Bearer $(gcloud auth print-identity-token)" \
  -H 'Content-Type: application/json' -d '{"type":"link"}'
```

Oczekiwana odpowiedź to `400` (brak `url`), a bez nagłówka `Authorization` `403`. To żądanie niczego nie zapisuje.

## Ustawienia

Zmienne z `variables.tf` przekazuje się w `--input-values`, po przecinku:

| Zmienna | Domyślnie | Znaczenie |
|---|---|---|
| `project_id` | brak, wymagana | Twój projekt |
| `region` | `europe-west1` | region zasobów; API Gateway nie jest dostępny we wszystkich |
| `content_retention_days` | `90` | po ilu dniach pliki są usuwane |
