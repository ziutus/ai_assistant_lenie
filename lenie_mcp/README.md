# lenie_mcp — serwer MCP (stdio lub HTTP na NAS)

Tworzenie notatek Obsidian z dokumentów Lenie z poziomu Claude Code desktop (i ChatGPT Desktop jako wtyczka
osobista). Projekt i decyzje: [ADR-030](../docs/adr/adr-030-mcp-server-notes-from-documents.md).

Serwer może działać na dwa sposoby:

- **HTTP w kontenerze `lenie-mcp` na NAS** (`http://192.168.200.7:8765/mcp`, token Bearer) — jedna instancja dla
  wszystkich Twoich urządzeń, nic nie instalujesz lokalnie. Zob. [Tryb HTTP](#tryb-http-kontener-na-nas).
- **stdio, proces uruchamiany lokalnie przez klienta** — dalej opisany niżej.

Serwer nie łączy się z bazą i niczego nie wystawia do internetu. Woła REST backendu na NAS (`x-api-key`), a vault
czyta i zapisuje na jeden z dwóch sposobów:

- **`remote` (zalecany):** przez bramkę `/vault/*` w backendzie, na kopii vaulta na NAS. Kontener
  `obsidian-headless-sync` rozsyła zmiany na Twoje urządzenia przez Obsidian Sync. Nie wymaga lokalnej ścieżki.
- **`local`:** bezpośrednio na dysku tego komputera (`LENIE_OBSIDIAN_VAULT`).

## Instalacja

```powershell
cd lenie_mcp
uv sync          # własne środowisko, jak pozostałe podprojekty
uv run pytest    # testy bez sieci
```

## Zmienne środowiskowe (poza repozytorium)

| Zmienna | Znaczenie |
|---|---|
| `LENIE_API_KEY` | klucz serwisowy (`kind=service`) — ten sam co dla skilla `/lenie-obsidian-note` |
| `LENIE_API_URL` | domyślnie `http://192.168.200.7:5055` |
| `LENIE_VAULT_MODE` | `remote` (NAS) lub `local` (dysk). Bez tej zmiennej: `local`, gdy ustawiono `LENIE_OBSIDIAN_VAULT`, w przeciwnym razie `remote` |
| `LENIE_OBSIDIAN_VAULT` | katalog vaulta na tym komputerze — **tylko dla trybu `local`**, w `remote` pomiń |
| `LENIE_MCP_ORG_WRITE` | `1` rejestruje narzędzia proponowania i zatwierdzania zmian w rejestrze organizacji. Domyślnie wyłączone w stdio i HTTP. |

Bramka `remote` (`GET /vault/note`, `GET /vault/find`, `POST /vault/apply`, tylko klucz `service`) jest wąska:
tylko `02-wiedza/`, tylko nowe pliki (bez nadpisywania), dopisek wyłącznie do `_index.md` z kontrolą hasha.

## Tryb HTTP (kontener na NAS)

Kontener `lenie-mcp` (`infra/docker/compose.nas.yaml`, port **8765**) działa w trybie `remote`, woła backend po
sieci Dockera (`lenie-ai-server:5000`) i przyjmuje wyłącznie żądania z nagłówkiem
`Authorization: Bearer <token>`; jedyny publiczny adres to `GET /healthz`. Sprawdzany jest też nagłówek `Host`
(`LENIE_MCP_ALLOWED_HOSTS`), a żądania z `Origin` przeglądarki są odrzucane.

**Sekrety** są w `/share/Container/lenie-env/lenie_mcp.env` na NAS (wzór: `infra/docker/lenie_mcp.env.example`):
`LENIE_API_KEY` — dedykowany klucz `service` (`lenie-mcp-nas`, można go odwołać niezależnie od klucza skilla) i
`LENIE_MCP_TOKEN` — token klienta.

**Wdrożenie** (tylko z domowej sieci LAN): `bash ./infra/docker/nas-deploy.sh lenie-mcp`.

**Rejestracja w Claude Code** — `.mcp.json` (token jest rozwijany ze zmiennej środowiskowej, nie wpisujemy go):

```json
{
  "mcpServers": {
    "lenie": {
      "type": "http",
      "url": "http://192.168.200.7:8765/mcp",
      "headers": { "Authorization": "Bearer ${LENIE_MCP_TOKEN}" }
    }
  }
}
```

**Alternatywa: `claude mcp add`** (bez edycji plików; składnia z [dokumentacji Claude Code](https://code.claude.com/docs/en/mcp)):

```powershell
$t = (ssh admin@192.168.200.7 "grep '^LENIE_MCP_TOKEN=' /share/Container/lenie-env/lenie_mcp.env").Split('=',2)[1]
claude mcp add --transport http --scope user lenie http://192.168.200.7:8765/mcp --header "Authorization: Bearer $t"
claude mcp list      # `lenie` powinno być połączone; w sesji: /mcp pokazuje narzędzia
```

- `--scope user` — wszystkie Twoje projekty (najwygodniejsze); `local` (domyślny) — tylko bieżący projekt;
  `project` zapisuje do `.mcp.json` w repo, więc **nie wpisuj tam tokenu** — użyj wpisu z `${LENIE_MCP_TOKEN}` powyżej.
- Ten sposób zapisuje token jawnym tekstem w konfiguracji użytkownika (`~/.claude.json`, poza repo). Po rotacji
  tokenu: `claude mcp remove lenie --scope user` i dodaj ponownie.
- Rozwijanie `${VAR}` w nagłówkach dokumentacja potwierdza dla `.mcp.json`; dla wpisu dodanego przez
  `claude mcp add-json` do `~/.claude.json` nie zostało to sprawdzone.

Token pobierz z NAS do zmiennej użytkownika, bez wypisywania go na ekran (PowerShell):

```powershell
$t = (ssh admin@192.168.200.7 "grep '^LENIE_MCP_TOKEN=' /share/Container/lenie-env/lenie_mcp.env").Split('=',2)[1]
[Environment]::SetEnvironmentVariable('LENIE_MCP_TOKEN', $t, 'User')   # po zmianie uruchom Claude Code od nowa
```

Rotacja tokenu: zmień wartość w pliku env na NAS i `docker restart lenie-mcp`, potem zaktualizuj zmienną u klientów.
Ruch jest zwykłym HTTP w sieci domowej (token idzie otwartym tekstem po LAN) — poza domem nie wystawiaj portu
8765 do internetu bez tunelu/TLS (Etap B2 w ADR-030).

## Rejestracja w Claude Code (stdio, lokalnie)

Plik `.mcp.json` (projektowy) albo konfiguracja użytkownika — wartości kluczy **nie** są wpisywane, tylko
rozwijane ze zmiennych środowiskowych. Tryb `remote`:

```json
{
  "mcpServers": {
    "lenie": {
      "type": "stdio",
      "command": "uv",
      "args": ["run", "--directory", "<ścieżka do repo>/lenie_mcp", "lenie-mcp"],
      "env": {
        "LENIE_API_KEY": "${LENIE_API_KEY}",
        "LENIE_VAULT_MODE": "remote"
      }
    }
  }
}
```

Dla trybu `local` zamień `LENIE_VAULT_MODE` na `"local"` i dodaj
`"LENIE_OBSIDIAN_VAULT": "${LENIE_OBSIDIAN_VAULT}"`.

**Wymagaj jawnej zgody na `obsidian_commit_package` i `organization_commit_cleanup`.** Nie dodawaj ich do listy auto-allow.

## Narzędzia

`company_registry_check(nip, krs, organization_id)` — odczyt CRBR, KRS, VAT i CEIDG po dokładnie jednym z trzech argumentów (organizacja używa zapisanych PL NIP/KRS); dane są niezaufane, ostrzeżenia to wskazówki do weryfikacji, a wyniki i propozycje numerów nie są zapisywane.

Odczyt: `lenie_get_document`, `lenie_list_analysis_runs`, `lenie_get_chunks`, `lenie_get_document_text`,
`obsidian_read_index`, `obsidian_read_note`, `obsidian_find_notes`.
Zapis (dwa kroki): `obsidian_propose_package` (nic nie zapisuje, zwraca podgląd i `proposal_id`) →
`obsidian_commit_package` (po jawnej zgodzie; zapis plików, potem `POST /document/<id>/obsidian_notes`).
Ponowne wywołanie `commit` z tym samym `proposal_id` po błędzie bazy powtarza tylko synchronizację.

Zapis wymaga wdrożonych na NAS endpointów `POST /document/<id>/obsidian_notes` oraz (tryb `remote`) `/vault/*`
(backend, ten sam PR).

### Porządkowanie rejestru organizacji

- `organization_list(query, organization_type, offset, limit)` szuka po nazwie i aliasach. Filtr `none` zwraca
  organizacje bez typu. Brak filtra zwraca wszystkie typy.
- `organization_get(organization_id, offset, limit)` zwraca szczegóły i osobne strony aliasów, krajów oraz
  dokumentów. Pokazuje źródło informacji, jeśli jego powiązanie widać w proweniencji pierwszego powiązanego
  dokumentu. Pełne podsumowania źródeł obu organizacji są dostępne w podglądzie scalenia.
- `organization_document_entities(document_id, offset, limit)` zwraca ID, typy, nazwy i warianty encji.
  Odczyt encji dokumentu prywatnego wymaga zgody użytkownika i `allow_private=true`.

Po ustawieniu `LENIE_MCP_ORG_WRITE=1` pokaż użytkownikowi dokładny wynik `organization_propose_cleanup(operations)`,
poproś o odrębną decyzję dla każdej pozycji, a potem wywołaj `organization_commit_cleanup(proposal_id)`. Jeśli
użytkownik zatwierdzi tylko część, utwórz nową propozycję i pokaż nowy podgląd. Scalaj wyłącznie rekordy o
zweryfikowanej tożsamości. W kontenerze ustaw zmienną w istniejącym `lenie_mcp.env`, który Compose już wczytuje.

Lista operacji i wymagane pola są w opisie narzędzia. Dostępne operacje to `merge`, `rename`,
`change_type`, `add_country`, `delete_organization`, `delete_alias`, `delete_entity`, `split_organization`,
`transcription_error`, `retype`, `move_entity`, `add_mention`, `add_ner_exclusion` i `delete_glossary_row`. Dla usuwania reguły
słownika podaj `entry_id` z raportu wcześniejszego zapisu lub z `GET /ner_channel_glossary`.

Jedna propozycja obejmuje maksymalnie 25 operacji. Wiersze jednego dokumentu lub jednej organizacji mogą być razem
tylko jako `delete_entity` i `retype` (jedna operacja na wiersz); pozostałe operacje na tych samych danych wymagają
kolejnej propozycji po zatwierdzeniu poprzedniej. Każdy identyfikator działa raz, przez 30 minut i w obrębie procesu. Przed zapisem serwer
porównuje stan widoczny przez REST ze stanem z podglądu; dla `delete_entity` i `retype` obejmuje to sam wiersz,
dokument bez tagów oraz nazwę, typ i aliasy powiązanej organizacji. Odmowa narzędzia zwraca jej powód. Backend sprawdza m.in. chronione źródła i zależności
przy usuwaniu organizacji (HTTP 409). REST nie udostępnia atomowego warunku zapisu na podstawie podglądu. Każda
operacja ma własną transakcję, a `move_entity` używa dwóch. Przy błędzie raport wskazuje ukończone pozycje, pozostałe
operacje oraz błąd lub
nieznany wynik wysłanego żądania. Serwer nie ponawia zapisów.

`move_entity` przenosi jedną encję `orgName` do istniejącej organizacji przez przejściową encję `productName`.
Organizacja źródłowa zostaje w rejestrze. Zapis zachowuje liczbę wystąpień i warianty. Podgląd odrzuca m.in.
operacje z danymi o wystąpieniach kontekstowych, których ta sekwencja nie zachowuje. Jeśli nazwa albo wariant
jest aliasem innej organizacji, najpierw przygotuj i zatwierdź osobne `delete_alias`. Po zapisie sprawdź nowy
globalny alias starego fragmentu w `alias_diff`. Gdy drugi zapis się nie powiedzie, raport ułatwia znalezienie
przejściowej encji `productName` i odzyskanie jej w edytorze encji dokumentu po zgodzie użytkownika.

Raport porównuje dostępne przez REST aliasy organizacji i reguły słownika kanału przed i po zapisie. Podział i
dodanie wzmianki raportują aliasy odpowiadające dopasowywanym formom. Przy dodawaniu wzmianki organizacji zarówno
fragment, jak i nazwa mogą stać się globalnymi aliasami. Ogólny fragment może przekierowywać późniejsze wzmianki
o innych organizacjach. Zmiana nazwy zachowuje starą nazwę jako alias. Scalenie przenosi istniejące aliasy.
Aby dodać także kanoniczną nazwę źródła jako nowy globalny alias, ustaw `make_global_alias=true`.
Oznaczenie błędu transkrypcji może utworzyć lub zmienić regułę słownika kanału. Podgląd zmian encji dokumentu
prywatnego wymaga osobnej zgody na odczyt i `allow_private=true` w operacji.
