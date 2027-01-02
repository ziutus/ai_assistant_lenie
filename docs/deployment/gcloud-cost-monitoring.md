# Monitorowanie kosztów Google Cloud

Standardowy eksport Cloud Billing do BigQuery dostarcza pozycje rozliczeń
z całego konta. Studio danych wysyła podsumowanie poprzedniego miesiąca.
Powiadomienia z budżetu informują o wydatkach w trakcie bieżącego miesiąca.

## 1. Włącz eksport do BigQuery

1. W [konsoli BigQuery](https://console.cloud.google.com/bigquery) wybierz
   projekt powiązany z monitorowanym kontem rozliczeniowym. W konfiguracji Lenie
   jest to projekt aplikacji. Utwórz zbiór danych `cloud_billing` w lokalizacji
   **Multi-region → EU**.
2. W [Cloud Billing](https://console.cloud.google.com/billing) wybierz konto
   rozliczeniowe i otwórz **Billing export → BigQuery export**. Przy
   **Standard usage cost** wybierz **Enable standard export**, wskaż projekt
   i zbiór `cloud_billing`, po czym zapisz. Do konfiguracji potrzebne są
   uprawnienia do zarządzania eksportem na koncie rozliczeniowym i dostępu do
   docelowego zbioru danych.
3. Sprawdź status **Enabled** i poczekaj na tabelę `gcp_billing_export_v1_…`.
   Projekt docelowy przechowuje dane rozliczeniowe wszystkich projektów na
   koncie. Standardowy eksport zawiera projekt, usługę, SKU, kwoty i ulgi.

Przy pierwszym włączeniu eksportu w lokalizacji **EU** Google uzupełnia dane
o zużyciu od początku poprzedniego miesiąca kalendarzowego. Pierwsze wiersze
mogą pojawić się po kilku godzinach. Uzupełnienie historii może potrwać do
pięciu dni. [Konfiguracja eksportu i wymagane uprawnienia](https://docs.cloud.google.com/billing/docs/how-to/export-data-bigquery-setup)
· [Dostępność danych](https://docs.cloud.google.com/billing/docs/how-to/export-data-bigquery-tables)

Ładowanie danych jest bezpłatne. BigQuery ma miesięczny darmowy limit 10 GiB
przechowywanych danych i 1 TiB danych przetworzonych przez zapytania w trybie
on-demand. Koszty pojawiają się po przekroczeniu odpowiedniego limitu.
[Cennik BigQuery](https://cloud.google.com/bigquery/pricing)

## 2. Przygotuj widok kosztów i miesięczny e-mail

W edytorze zapytań BigQuery podstaw pełną ścieżkę tabeli eksportu za
`PROJECT_ID.cloud_billing.TABLE_ID`. Uruchom zapytanie i zapisz je jako widok
`monthly_billing_report` w zbiorze `cloud_billing` w lokalizacji EU.

```sql
WITH charges AS (
  SELECT
    invoice.month AS miesiac,
    COALESCE(project.id, 'Pozycje na poziomie konta') AS projekt,
    COALESCE(service.description, 'Pozostałe') AS usluga,
    COALESCE(sku.description, 'Pozostałe') AS sku,
    cost_type AS typ_kosztu,
    currency AS waluta,
    CAST(cost AS NUMERIC) AS koszt,
    COALESCE((
      SELECT SUM(CAST(c.amount AS NUMERIC))
      FROM UNNEST(credits) AS c
    ), 0) AS ulgi
  FROM `PROJECT_ID.cloud_billing.TABLE_ID`
  WHERE invoice.month = FORMAT_DATE(
    '%Y%m', DATE_SUB(CURRENT_DATE('Europe/Warsaw'), INTERVAL 1 MONTH)
  )
)
SELECT
  miesiac, projekt, usluga, sku, typ_kosztu, waluta,
  SUM(koszt) AS koszt_przed_ulgami,
  SUM(ulgi) AS ulgi,
  SUM(koszt + ulgi) AS koszt_po_ulgach
FROM charges
GROUP BY miesiac, projekt, usluga, sku, typ_kosztu, waluta
```

W raporcie wybieramy miesiąc faktury przez `invoice.month`. Suma rozliczenia
obejmuje podatki, korekty i różnice zaokrągleń, także wiersze bez projektu.
Kwoty ulg mają własny znak. Dodaj je do `cost` i zaokrąglij dopiero sumę
końcową. Suma odpowiada rozliczeniu miesiąca, a datę i kwotę płatności
kartą sprawdzisz w **Transactions**. Żeby zweryfikować raport, porównaj
pełną sumę eksportu za wybrany miesiąc z **Billing → Cost table** bez
filtrów ograniczających projekty lub usługi.
[Przykłady obliczeń](https://docs.cloud.google.com/billing/docs/how-to/bq-examples)
· [Tabela kosztów](https://docs.cloud.google.com/billing/docs/how-to/cost-table)

1. W [Studio danych](https://datastudio.google.com/) utwórz raport
   **Miesięczne koszty Google Cloud (PLN)**. Wybierz **Dodaj dane → BigQuery**
   i wskaż widok `monthly_billing_report`.
2. Dodaj kartę z sumą `koszt_po_ulgach` oraz tabelę z miesiącem
   rozliczeniowym, projektem, usługą i SKU. Pokaż `ulgi` i
   `koszt_po_ulgach`. Sortuj malejąco według kosztu po ulgach.
3. Wybierz **Udostępnij → Zaplanuj dostarczanie → E-mail**. Wskaż odbiorcę
   raportu i ustaw pierwszy termin na **7. dzień miesiąca o 09:00**
   w strefie czasu polskiego. Wybierz powtarzanie niestandardowe
   **co 1 miesiąc, 7. dzień miesiąca**. Po zapisaniu sprawdź odbiorcę
   i następny termin na liście harmonogramów.

[Połączenie Studio danych z BigQuery](https://docs.cloud.google.com/data-studio/connect-to-google-bigquery)
· [Planowanie wysyłki raportu](https://docs.cloud.google.com/data-studio/schedule-automatic-report-delivery)

## 3. Włącz alerty w trakcie miesiąca

W **Billing → Budgets & caps** utwórz lub sprawdź miesięczny budżet na całe
konto. Wybierz uwzględnianie ulg i ustaw progi oparte na faktycznych
wydatkach. W konfiguracji Lenie budżet `All_costs` wynosi 30 PLN,
a progi alarmowe to 33%, 80% i 100% (9,90 PLN, 24 PLN i 30 PLN).
Sprawdź odbiorców powiadomień. Przekroczenie progu w zwykłym budżecie
wysyła alert, a usługi nadal działają.
[Budżety i alerty Cloud Billing](https://docs.cloud.google.com/billing/docs/how-to/budgets)

## Strony kosztów w Lenie

W menu **System** są trzy pozycje:

- **Wydatki łącznie** (`/costs`): koszty wybranego miesiąca z obu źródeł,
  z osobną sumą dla każdej waluty, bez przeliczania kursów.
- **Koszty LLM** (`/llm-costs`): wywołania modeli zarejestrowane przez Lenie.
- **Koszty Google Cloud** (`/cloud-costs/gcp`): rachunek całego konta za
  miesiąc faktury (domyślnie poprzedni), projekt → usługa → SKU, ulgi, data
  ostatniego eksportu i kolejne miesiące.

Każda następna chmura (np. AWS) dostaje własną stronę `/cloud-costs/<chmura>`
i własny endpoint.

[Rejestr wywołań modeli](nas/cost-ledger.md) i Cloud Billing mogą zawierać ten
sam koszt: modele wywoływane przez Vertex AI płaci się w rachunku Google Cloud.
Strona „Wydatki łącznie” pokazuje je wtedy, ale ich nie dolicza. Nie obejmuje
AWS, abonamentów ani prądu NAS.

### Dostęp backendu

1. Nadaj istniejącemu kontu `ingest-nas` odczyt zbioru `cloud_billing`
   i uruchamianie zapytań: `bash infra/gcloud/bootstrap/billing.sh PROJECT_ID`.
   Organizacja blokuje tworzenie nowych kluczy kont serwisowych, dlatego NAS
   używa klucza, który już ma.
2. W konfiguracji backendu (Vault) ustaw:
   - `GCP_BILLING_TABLE` = `PROJECT_ID.cloud_billing.gcp_billing_export_v1_…`,
   - `GCP_BILLING_SERVICE_ACCOUNT_KEY` = ta sama wartość co
     `GCP_INGEST_PULL_SERVICE_ACCOUNT_KEY`.
3. Zrestartuj backend.

Bez tych zmiennych strona pokazuje brak konfiguracji. Błąd odczytu i miesiąc
bez danych są pokazywane osobno i nigdy jako koszt 0.

### Jak działa odczyt

`backend/library/gcp_billing.py` (`GET /cloud_costs/gcp?month=YYYY-MM`, tylko
klucz `user` lub `service`) jednym zapytaniem agreguje 13 ostatnich miesięcy
według zasad z widoku raportowego powyżej. Wynik jest przechowywany 10 minut,
a zapytanie ma limit `maximumBytesBilled` 1 GB.
