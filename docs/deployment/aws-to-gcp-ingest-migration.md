# Migracja bufora zapisu z AWS na Google Cloud

**Stan: etap 2 w toku.** Wdrożone: bootstrap, bucket na treści, baza Firestore `ingest` funkcja `ingest-url-add` i API Gateway z kluczem ([instrukcja](gcloud-ingest-setup.md)). Kod pobierania na NAS (job `gcp_ingest_pull`) i konto do odczytu są gotowe; NAS zacznie pobierać po ustawieniu klucza i wdrożeniu. Decyzje: [ADR-042](../adr/adr-042-gcp-ingest-buffer.md).

## Zakres

Zapasowa ścieżka zapisu wtyczki Chrome: API Gateway `/url_add`, Lambda, bucket S3 na tekst i HTML, tabela DynamoDB, konfiguracja w SSM oraz klucz KMS, którym odblokowuje się Vault na NAS.

Poza zakresem (zostaje na AWS): DNS `lenie-ai.eu` w Route53, landing page, repozytorium Helm, certyfikaty, organizacja kont.

## Etap 0. Przygotowanie

- Sprawdzić, czy job `legacy_aws_pull` działa (ostatni udany przebieg w `import_logs`).
- Sprawdzić, czy każdy wpis z DynamoDB jest na NAS (po UUID, dla typu `link` po URL).
- Potwierdzić, które parametry SSM są jeszcze potrzebne.

## Etap 1. Infrastruktura przez Infrastructure Manager

Katalog `infra/gcloud/ingest/`, kod funkcji (`url_add.py`, `requirements-url-add.txt`) płasko obok konfiguracji, żeby trafiał do usługi razem z nią. Terraform `1.16.5` ustawiony jawnie (płatna wersja; do 500 zasobów miesięcznie bez opłaty, osobno czas Cloud Build i storage).

1. **Bootstrap (ręcznie, raz):** włączenie API, konto serwisowe do wdrożeń.
2. **Pierwsze wdrożenie z lokalnego katalogu:** sam bucket z regułą usuwania po 90 dniach. Najpierw preview, potem deployment; przejrzeć rewizje, stan i logi Cloud Build.
3. **Reszta zasobów, kolejnymi rewizjami:** Firestore, funkcja, API Gateway z kluczem, sekret w Secret Manager, konto tylko do odczytu dla NAS, alert budżetowy.
4. **Wdrażanie z Gita:** po opanowaniu ręcznego obiegu. Preview na PR, wdrożenie po scaleniu do `main`.

Uprawnienia: funkcja zapisuje do Firestore i bucketu; konto NAS tylko czyta, dostęp do plików ma nadany na bucket bufora. Klucz konta NAS trafia do Vault, nie do repozytorium ani do stanu Terraforma.

## Etap 2. Kod

**Funkcja `url_add`:**

- Ten sam kontrakt żądania i odpowiedzi co `infra/aws/serverless/lambdas/url-add/lambda_function.py`. Różnica: błędne żądanie dostaje 400 i `{"message": ...}` (Lambda: brak `url`/`type` to 500 i sam napis).
- ID dokumentu w Firestore = UUID; `created_at` w tym samym formacie co dziś.
- Obsługa `OPTIONS` zadeklarowana w specyfikacji API Gateway: wtyczka sprawdza nią dostępność endpointu (`probeEndpoint()`), bez niej uzna adres za niedziałający.

**Bridge na NAS:**

- Z `legacy_aws_pull_service.py` wydzielić wspólny import i dwa źródła: AWS i GCP.
- Źródło GCP ma własny znacznik ostatniego udanego przebiegu i zapytanie `created_at >= since`.
- Nowy typ joba wymaga migracji Alembica (`ck_jobs_type`, `scheduled_tasks`) i wpisu na liście jobów.
- Testy jednostkowe obu źródeł.

## Etap 3. Praca równoległa

- Bridge czyta oba źródła.
- Nowa wersja wtyczki: adres `*.gateway.dev` i nowy klucz jako zapas za NAS, uprawnienie w manifeście. Aktualizacja także w folderze dystrybucyjnym dla telefonów.

## Etap 4. Przełączenie

- Po 2–4 tygodniach bez nowych wpisów na AWS: ostatni przebieg bridge'a i kontrola jak w etapie 0.
- Archiwum bucketu S3 i tabeli DynamoDB na NAS. Historii nie przenosimy do GCP.
- Dopiero po weryfikacji archiwum, za zgodą właściciela: usunięcie stacków CloudFormation, bucketu, tabeli, użytkownika IAM bridge'a i parametrów SSM.
- Aktualizacja dokumentacji AWS i `CLAUDE.md`.

## Etap 5. Vault: AWS KMS → Cloud KMS

Osobna operacja, tylko z domowej sieci i po zrobieniu kopii danych Vault.

- Stary blok `seal` dostaje `disabled = "true"`, dodajemy blok `gcpckms`, uruchamiamy `vault operator unseal -migrate` z recovery keys.
- Wymaga przestoju i działających **obu** kluczy KMS w trakcie.
- Klucza AWS nie usuwamy, dopóki Vault po restarcie nie odblokuje się sam nowym kluczem.

## Do sprawdzenia w trakcie

- Czy wdrożenie z Gita w Infrastructure Manager obsługuje nasz układ katalogów.
- Cennik Cloud KMS.
