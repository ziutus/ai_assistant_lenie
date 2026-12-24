# Instalacja bufora zapisu w Google Cloud

Dla osoby, która chce uruchomić bufor wtyczki Chrome we **własnym** projekcie Google Cloud. Tło: [ADR-042](../adr/adr-042-gcp-ingest-buffer.md), [plan](aws-to-gcp-ingest-migration.md).

**Stan: w budowie.** Konfiguracja tworzy na razie bucket na przechwycone treści i bazę Firestore `ingest`. Bufor jeszcze nie przyjmuje zapisów: brakuje funkcji i API Gateway.

## Wymagania

- Projekt Google Cloud z włączonym rozliczaniem.
- Konto z prawem włączania API, tworzenia kont serwisowych i nadawania ról w tym projekcie (np. Owner).
- `gcloud` CLI i powłoka bash (na Windows: Git Bash). Terraform na komputerze nie jest potrzebny, uruchamia go Infrastructure Manager.

Koszt: opłata Infrastructure Managera za zasoby zaczyna się powyżej 500 zasobów miesięcznie; osobno liczone są Cloud Build i Cloud Storage.

## 1. Logowanie

```bash
gcloud auth login
```

## 2. Bootstrap (raz)

```bash
./infra/gcloud/bootstrap/ingest.sh TWOJ_PROJECT_ID
```

Skrypt:

1. włącza API Infrastructure Managera, Cloud Build i Firestore,
2. tworzy konto `infra-manager@TWOJ_PROJECT_ID.iam.gserviceaccount.com`, na którym wykonuje się Terraform,
3. nadaje mu rolę `roles/config.agent`,
4. daje Twojemu kontu prawo zlecania wdrożeń na tym koncie,
5. nadaje mu `roles/storage.admin` ograniczone do bucketów o nazwie `TWOJ_PROJECT_ID-ingest*`,
6. nadaje mu `roles/datastore.owner` (Firestore, na cały projekt).

## 3. Preview

W katalogu `infra/gcloud/ingest`:

```bash
cd infra/gcloud/ingest
P=TWOJ_PROJECT_ID
ARGS="--location=europe-west1 --local-source=. --tf-version-constraint=1.16.5
      --input-values=project_id=$P
      --service-account=projects/$P/serviceAccounts/infra-manager@$P.iam.gserviceaccount.com"

gcloud infra-manager previews create projects/$P/locations/europe-west1/previews/ingest-1 $ARGS
```

Preview niczego nie tworzy. Plan i logi: Cloud Console → Infrastructure Manager → Previews. Uprawnień do tworzenia zasobów preview nie sprawdza. Kolejny preview wymaga nowej nazwy.

## 4. Wdrożenie

```bash
gcloud infra-manager deployments apply projects/$P/locations/europe-west1/deployments/ingest $ARGS
```

To samo polecenie po zmianie konfiguracji tworzy nową rewizję wdrożenia. Stan: Cloud Console → Infrastructure Manager → Deployments → `ingest`.

Usunięty obiekt Cloud Storage trzyma jeszcze przez 7 dni (domyślny soft delete).

Baza `ingest` ma ochronę przed usunięciem. Darmowy limit Firestore obejmuje jedną bazę na projekt: jeśli masz już inną, ta będzie płatna (przy ruchu jednej osoby to ułamki centa).

## Ustawienia

Zmienne z `variables.tf` przekazuje się w `--input-values`, po przecinku:

| Zmienna | Domyślnie | Znaczenie |
|---|---|---|
| `project_id` | brak, wymagana | Twój projekt |
| `region` | `europe-west1` | region zasobów; API Gateway nie jest dostępny we wszystkich |
| `content_retention_days` | `90` | po ilu dniach pliki są usuwane |
