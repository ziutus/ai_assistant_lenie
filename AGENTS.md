# AGENTS.md — reguły operacyjne Lenie NAS

## Kontekst projektu i skille

- Przed pracą z kodem przeczytaj [CLAUDE.md](CLAUDE.md): opis projektu, mapa podprojektów,
  komendy, testy i architektura (Codex nie ładuje go sam). Przed pracą w podkatalogu przeczytaj
  też jego `CLAUDE.md`, jeśli istnieje.
- Skille projektu są w `.agents/skills/<nazwa>/SKILL.md` i to jest jedyne źródło procedur
  (Codex: `$nazwa`, Claude Code: `/nazwa`). Pliki w `.claude/commands/` tylko do nich odsyłają.
  Nową lub zmienioną procedurę zapisuj w skillu, nie w komendzie.
- Skille korzystają ze zmiennych `LENIE_API_KEY` (klucz serwisowy), `LENIE_API_KEY_USER`
  (klucz użytkownika) i `LENIE_OBSIDIAN_VAULT` (katalog vaulta). Nie wypisuj ich wartości
  i nie zapisuj w repozytorium.

## „Przeanalizuj wyszukiwanie #123”

Numer to identyfikator śladu wyszukiwania. Odczytaj go przez `GET /search/traces/123`
(API NAS, nagłówek `x-api-key`; sam odczyt, zgoda niepotrzebna) i nie zgaduj, co system
zrobił. Opis pól i kolejność diagnozy: [docs/search-hybrid.md](docs/search-hybrid.md#ślad-wyszukiwania).

## Konwencje

- **Każdy prompt do LLM, bez wyjątku, trafia do wersjonowanych `prompt_templates`** (edycja na `/prompt-templates`), a każdy zapisany wynik przechowuje wersję prompta, żeby dało się porównywać skuteczność wersji. Nowego prompta nie zapisuj na sztywno w kodzie; zmieniając istniejący zaszyty prompt, przenieś go do tabeli. Przed pracą z LLM przeczytaj [docs/llm-features-howto.md](docs/llm-features-howto.md) (§3).
- Kosztowne analizy korzystające z mocnych, płatnych modeli zawsze pomijaj w „Uruchom wszystkie analizy” i informuj o tym w opisie przycisku.

- Komunikacja z użytkownikiem po polsku; pliki `CLAUDE.md` po angielsku.
- Użytkownik testuje każdą ukończoną zmianę produktową na NAS. Po implementacji i weryfikacji
  wdróż ją na NAS do slotu testowego (albo, w wyjątkach, na produkcję) i podaj adres testowy,
  patrz „Test w slocie, produkcja tylko z `main`”. Nie uznawaj zmiany za oddaną przed
  wdrożeniem, chyba że użytkownik chce pracy tylko lokalnej albo bez wdrożenia.
- Zawsze feature branch i PR do `main`, nigdy commit prosto na `main`.
- `.gitattributes` wymusza LF w całym repo; nie walcz z tym na Windows.
- Hooki pre-commit skanują sekrety (gitleaks, TruffleHog). Nie omijaj ich `--no-verify`.
  Działają dopiero po instalacji w klonie (`scripts/setup-dev-hooks.ps1`,
  `docs/security/dev-hooks-setup.md`); bez `.git/hooks/pre-commit` commity nie są skanowane.
- Zależności Pythona tylko przez `uv`, nigdy `pip`.
- Dokumentacja opisuje stan bieżący, nie jest dziennikiem prac.
- W PR i issues nie podawaj numerów kont AWS (pisz "personal AWS account").

## Widok na telefonie

Każda nowa lub zmieniana strona frontendu ma działać także na telefonie (szerokość ok. 412 px), nie tylko na komputerze.

- Strona nie przewija się w bok: `document.documentElement.scrollWidth` równa się szerokości ekranu.
  Szeroka tabela lub kod przewija się wewnątrz siebie.
- Układ wielokolumnowy przechodzi w jedną kolumnę do 768 px; przyklejone panele przestają być przyklejone,
  a długie spisy, filtry i rzędy rzadziej używanych przycisków są domyślnie zwinięte.
- Przyciski mają ok. 44 px wysokości, a akcja usuwająca nie stoi tuż obok zwykłej.
- Element `sticky` używa `top: var(--top-bar-height, 0px)`, bo na telefonie jest stały pasek u góry.
- Zwijanie i układ rób w CSS (`@media (max-width: 768px)`), nie przez `matchMedia` (`jsdom` go nie ma);
  wspólne reguły są w `src/modules/shared/styles/index.css`. Widok komputerowy ma zostać bez zmian.
- Przy zmianie widoku sprawdź render w obu szerokościach (emulacja telefonu, tylko odczyt) i napisz
  w raporcie, co sprawdziłeś.

## Menu rozwijane elementów

Każdy element pokazywany w interfejsie jako osobny byt (chip, podświetlona wzmianka w tekście,
pozycja listy z wykrytym lub dodanym wynikiem) ma własne menu rozwijane.

- Minimum to pozycja „Dane do debug” (`DEBUG_DATA_LABEL`, `src/modules/shared/utils/debugData.ts`).
- Element widoczny w kilku miejscach (chip i wzmianka w tekście) otwiera w nich to samo menu,
  lewym przyciskiem.
- Dodając nowy typ elementu, zapytaj użytkownika, jakie akcje ma mieć jego menu. Brak odpowiedzi
  nie zwalnia z minimum.
- Test regresyjny sprawdza, że kliknięcie otwiera menu.

## Ostrożność przy danych i środowisku

- Przed zmianą danych produkcyjnych (PATCH/POST/SQL na NAS, SSM) wyjaśnij, co i dlaczego
  zmienisz, i poczekaj na zgodę. Odczyty nie wymagają zgody.
- Wyjątek: po wdrożeniu agent może sam ponowić automatyczną analizę na dokumencie, którego
  dotyczy zadanie. Obejmuje to tylko wyniki, które analiza i tak zastępuje; ręcznie
  zatwierdzone i zignorowane pozycje zostają. Koszt modeli do 0,05 USD na zadanie, a w
  raporcie agent podaje, co uruchomił i ile to kosztowało (kwota i waluta z `llm_usage_logs`).
- Błędy NER/encji: najpierw przyczyna i proponowana poprawka, kod dopiero po zgodzie.
- Nie sprawdzaj endpointów zapisu "oczekiwanym błędem" na prawdziwym ID.
- Nie scalaj kontaktów ani osób, których tożsamości nie da się zweryfikować.
- Przed wdrożeniem sprawdź, czy na NAS nie trwa resync RAID (`/proc/mdstat`).
- Nie puszczaj `nas-deploy.sh` przez `| tail`: maskuje kod wyjścia.
- Przed nową migracją Alembica sprawdź w `backend/alembic/versions/`, czy ID rewizji jest wolne.
- Testy w przeglądarce rób na lokalnym dev-serverze, żeby nie nadpisać klucza API
  zapisanego we frontendzie na NAS.
- Przy zmianie widoku zweryfikuj na docelowej trasie treść, grupowanie i liczniki,
  których dotyczy zgłoszenie. Test regresyjny powinien obejmować wspólny widok
  z różnymi typami danych, jeśli użytkownik ma zobaczyć je razem. Odczyt API
  potwierdza dane, a zgodność interfejsu potwierdza render widoku.
- Notatki Obsidian: bez cyrylicy, ze źródłem (UUID Lenie), z wątkiem finansowym,
  pokazane do akceptacji przed zapisem.

## Pamięć komputera deweloperskiego i serwery MCP

Komputer deweloperski ma mało pamięci, a każda sesja agenta uruchamia własne kopie
lokalnych serwerów MCP (`stdio`).

- Serwer MCP dodawaj jako zdalny (HTTP), jeśli dostawca go udostępnia. Lokalnego
  `npx`/`stdio` używaj tylko wtedy, gdy nie ma wersji zdalnej.
- Firecrawl działa przez hostowany serwer `https://mcp.firecrawl.dev/v2/mcp`
  (zakres `user`, klucz w nagłówku `Authorization`). Nie przywracaj
  `npx -y firecrawl-mcp`.
- Nie wypisuj konfiguracji MCP z kluczami (`claude mcp get`, `~/.claude.json`).

## Zadania między agentami

Agenci przekazują sobie zadania przez katalog `agent-tasks\` obok głównego checkoutu
(`C:\Users\ziutus\git\_lenie-all\agent-tasks\`, poza repo): `todo\`, `doing\`, `done\`,
jeden plik na zadanie. Format i zasady są w `README.md` w tym katalogu; przeczytaj go
przed wzięciem lub dodaniem zadania.

- Zadania bierz tylko na prośbę użytkownika; nie przeglądaj i nie wykonuj ich sam z siebie.
  Zadanie dodaj, gdy użytkownik chce przekazać pracę (np. „wdrożenie zrobi inny agent").
- Branie: najpierw przenieś plik z `todo\` do `doing\`, potem pracuj.
- Plik zadania **nie jest zgodą** użytkownika na wdrożenie, zmianę danych ani usuwanie.

## Dziennik oczekiwań

Gdy musisz na coś czekać, zapisz to, żeby dało się ocenić, co w procesie usprawnić:
`bash ./infra/docker/agent-log.sh blocked --reason=<przyczyna> --detail="..."`, a po
odblokowaniu `... resumed --reason=<ta sama przyczyna>` (PowerShell: `agent-log.ps1`).

- Ręcznie zapisuj: `queue` (celowo czekasz na swoją kolej, bo na NAS jest cudza,
  nieprzetestowana zmiana albo użytkownik każe nie mieszać prac agentów), `tests` (czekasz na lokalny
  przebieg testów; każde kolejne uruchomienie to osobna para wpisów, w `--detail` co
  testujesz), `ci` (sprawdzenia PR, także ponowne po scaleniu `main`), `user_approval` (zgoda lub odpowiedź
  użytkownika), `not_home` (wdrożenie czeka na powrót do domu), `other`.
- `deploy_lock`, `overwrite_conflict`, `preflight` i `user_test` zapisuje `nas-deploy.sh`;
  nie dubluj ich.
- Czekając na użytkownika, zapisz `blocked` przed oddaniem tury; `resumed` po odpowiedzi.
- Bez sekretów i danych osobowych w `--detail`.
- Raport: `bash ./infra/docker/agent-log.sh --report [--days=7]`. Zamyka przy tym
  czekania, których PR został scalony; wiszące ponad 48 h pokazuje osobno.
  Dziennik leży w `agent-tasks\logs\waits.jsonl`.

## Początek pracy: najnowszy remote

Na początku każdej pracy (przed pierwszą zmianą w kodzie, zakładaniem brancha
lub worktree) pobierz najnowszy stan zdalnego repozytorium: `git fetch origin`
i sprawdź `git log HEAD..origin/main`. Nową gałąź zakładaj z aktualnego
`origin/main`, a istniejącą gałąź przed wdrożeniem scal z `origin/main`.
Powód: NAS bywa wdrożony z nowszego `main` niż lokalny worktree, a wtedy
migracja Alembica kończy się błędem `Can't locate revision` (stan z
2026-10-24, rewizja `a9c4e7d1b362`).

## Testy: lokalnie tylko dotknięte, całość w GitHub Actions

Pełne zestawy testów (backend `pytest tests/unit/` i frontend `vitest`) uruchamia
workflow `.github/workflows/tests.yml` na każdym PR do `main`. Lokalnie pełny
przebieg trwa kilkanaście minut i obciąża komputer, więc go nie uruchamiaj.

- Backend: uruchom tylko pliki testów zmienionych modułów (i testy kodu, który je
  importuje): `cd backend && PYTHONPATH=. .venv/Scripts/python -m pytest tests/unit/test_<moduł>.py -q`.
- Frontend: `cd web_interface_react && npx vitest run --changed origin/main`.
- Zmiana samego frontendu nie wymaga testów backendu i odwrotnie.
- Pełny wynik sprawdź w PR (`gh pr checks <nr> --watch`) przed wdrożeniem.
  Czerwony test to taka sama blokada jak alert CodeQL.
- Pełny przebieg lokalny tylko na prośbę użytkownika albo gdy GitHub Actions jest niedostępny.
- `ner_service/`, `lenie_mcp/` i `whatsapp_bridge/` nie są objęte workflow: po
  zmianie w nich uruchom ich testy lokalnie.

## Koniec pracy: PR i uwagi z GitHuba przed wdrożeniem

Ostatni etap przed zgłoszeniem zmiany jako gotowej i przed wdrożeniem na NAS:
wypchnij branch, otwórz PR (draft wystarczy) i sprawdź uwagi z GitHuba. Dopiero
potem wdrażaj i zgłaszaj koniec. Powód: CodeQL i boty (np. alert „Incomplete URL
substring sanitization" w teście, PR #941) wychwytują rzeczy, które wymuszają
poprawkę kodu i drugie wdrożenie; wcześniejszy PR oszczędza ten drugi obieg.

- Po `gh pr create` poczekaj na wynik sprawdzeń: `gh pr checks <nr> --watch`
  (CodeQL trwa kilka minut).
- Przeczytaj uwagi: `gh api repos/ziutus/ai_assistant_lenie/pulls/<nr>/comments`,
  `.../pulls/<nr>/reviews` i `.../issues/<nr>/comments`.
- Każdą uwagę popraw (albo napisz w raporcie, dlaczego nie), ponów testy, wypchnij
  i dopiero wtedy wdróż. Nie wdrażaj z otwartym alertem, który dotyczy
  zmienionego kodu.
- Wyjątek: pilny hotfix na wyraźne polecenie użytkownika. Wtedy wdróż od razu,
  a uwagi z GitHuba sprawdź zaraz po wdrożeniu i zgłoś.
- Dotyczy to tylko zmian wdrażanych na NAS; zasady „tylko z domowej sieci LAN"
  poniżej pozostają bez zmian.

## Dostęp do NAS i wdrożenia

- **Odczyt API NAS z Codexa na Windows.** Jeśli `GET` do `http://192.168.200.7:5055`
  w sandboxie kończy się błędem połączenia, ponów to samo żądanie raz z opcją
  `sandbox_permissions: "require_escalated"`, jeśli profil sesji na to pozwala.
  Użyj klucza z bieżącej sesji w nagłówku `x-api-key` zgodnie z instrukcją skilla.
  Uprawnienie narzędzia do połączenia z LAN jest odrębne od zgody na zmianę danych.
  Jeśli odczyt nadal się nie uda, podaj konkretny wynik: odmowę uprawnień,
  błąd połączenia albo kod HTTP. Sam błąd połączenia w sandboxie nie potwierdza awarii NAS.
- SSH do NAS: zawsze użytkownik `admin` (`ssh admin@192.168.200.7`). Gołe
  `ssh 192.168.200.7` bez wpisu w `~/.ssh/config` łączy się jako lokalny
  użytkownik Windows i jest odrzucane. Zalecany wpis:
  `Host nas 192.168.200.7` / `HostName 192.168.200.7` / `User admin`
  (plik musi nazywać się `config`, nie `config.txt`).
- Wdrożenie: `bash ./infra/docker/nas-deploy.sh <usługa>` przez narzędzie Bash.
  Użytkownik w PowerShellu używa `.\infra\docker\nas-deploy.ps1 -Service <usługa>
  -Reason "..."`: to cienkie opakowanie na ten sam `nas-deploy.sh` (znajduje Git
  Bash, nie WSL), więc ma te same funkcje — blokadę, preflight, rejestr agentów,
  `-Reason`, `-ListDeploys`, `-MarkDone`. Użytkownik, host i ścieżka Dockera są
  na górze skryptu; szczegóły w [NAS_Deployment.md](docs/CICD/NAS_Deployment.md).

- **Deploy tylko z domowej sieci LAN, nigdy przez VPN.** NAS (`192.168.200.7`)
  wdrażamy wyłącznie wtedy, gdy użytkownik jest w domu, w tej samej sieci co
  NAS. Gdy jest poza domem (VPN włączony albo nie), nie wdrażaj na NAS
  (`nas-deploy.sh`, `ssh`/`docker` na NAS). Samo rozłączenie VPN nie pomaga:
  poza domem NAS jest po prostu nieosiągalny. Zrób kod, testy i commit
  lokalnie, a w raporcie napisz, że wdrożenie czeka na powrót użytkownika do
  domu (nie „na rozłączenie VPN"). Nie próbuj też „sprawdzać, czy NAS
  odpowiada" przez SSH i nie proś o włączanie lub wyłączanie VPN. Wyjątek tylko
  na wyraźne polecenie użytkownika w danej sesji.
- Gdy użytkownik pracuje przez VPN (jest poza domem), **nie wdrażaj na NAS**:
  wdrożenie przez VPN jest wolne i zawodne (zrywa SSH i push do rejestru).
  Skończ pracę do commita/PR i zgłoś, że wdrożenie czeka. Nie ponawiaj
  `nas-deploy.sh` i nie pytaj użytkownika, gdzie jest: sam ponów sprawdzenie
  sieci z następnego punktu, gdy wrócicie do tematu (nowa wiadomość, „jestem w
  domu"), albo gdy użytkownik wyraźnie nie poleci wdrożyć mimo VPN-a.
- **Przed każdym wdrożeniem sam sprawdź, czy użytkownik jest w domu — nie
  pytaj o to użytkownika.** Warunek: komputer ma adres IPv4 z sieci
  `192.168.200.x` na fizycznej karcie (Ethernet / Wi-Fi), a nie na adapterze
  VPN. To lokalne sprawdzenie, które nie dotyka NAS-a (w odróżnieniu od
  `ssh`/`ping` na `192.168.200.7`, zabronionych wyżej):
  `Get-NetIPAddress -AddressFamily IPv4 | Where-Object IPAddress -like '192.168.200.*' | Select-Object InterfaceAlias, IPAddress`
  (PowerShell). Adres `192.168.200.x` na karcie fizycznej = w domu, wdrażaj bez
  dodatkowego pytania (na tym komputerze to `vEthernet (Zewnetrzny1)`, most
  Hyper-V nad kartą fizyczną, nie VPN). Brak takiego adresu albo wynik tylko
  na adapterze VPN (WireGuard, OpenVPN, TAP, `tun`) = poza domem, nie wdrażaj.
  Gdy użytkownik napisze, że jest w domu, a sprawdzenie temu przeczy, zapytaj,
  zamiast wdrażać. Wynik sprawdzenia zapisz w raporcie jednym zdaniem.

## Test w slocie, produkcja tylko z `main`

Zmianę backendu lub frontendu użytkownik testuje w slocie obok produkcji
(porty `310N`/`510N`), nie na produkcji:

1. Wypchnij branch z PR, poczekaj na sprawdzenia i wdróż:
   `bash ./infra/docker/nas-deploy.sh --slot auto --reason "..."`
   (PowerShell: `-Slot auto`). Podaj użytkownikowi adres frontendu i backendu ze skryptu.
2. Po akceptacji użytkownika zmerguj PR, wdróż na produkcję z aktualnego `origin/main`
   i zwolnij slot (`--slot auto --release`).

Slot domyślnie działa na **produkcyjnej bazie**: zmiany danych są prawdziwe i obowiązują
zasady z sekcji „Ostrożność przy danych i środowisku”. Sloty 1 i 2 są standardowe, 3 i 4
powstają w razie potrzeby, jeśli NAS ma zapas. Cudzego slotu nie przejmuj ani nie
zwalniaj bez zgody użytkownika (`--list-deploys` pokazuje zajęte).

**Własna baza slotu.** Gałąź z nową migracją Alembica dostaje ją automatycznie, więc migrację
też testuje się w slocie, nie na produkcji. `--own-db` (PowerShell `-OwnDb`) wymusza kopię,
gdy test ma zapisywać dane bez dotykania produkcji; `--refresh-db` bierze świeżą. To kopia
z nocnego szablonu (`lenie-template`, do doby opóźnienia), usuwana przy `--release`. Pliki
zostają tylko do odczytu. Migracja trafia na produkcję dopiero po merge'u, z `origin/main`;
podaj użytkownikowi, że slot testował ją na kopii.

**Worker w slocie.** Zmianę zadania z kolejki testuj z `--worker typ1,typ2` (PowerShell
`-Worker`): podaj tylko typy, które branch zmienia; baza jest wtedy własna. Worker slotu nie ma
schedulera, więc zadanie trzeba zakolejkować w slocie. Feedów, Obsidiana, WhatsAppa, kolejek
chmurowych i `document_prepare` slot nie uruchamia.

**Wyjątki** (slot ich nie obejmuje, więc test idzie z brancha na produkcji, zasadami
poniżej): zmiany `backend/imports` i zadań, których worker slotu nie uruchamia, harmonogram
(scheduler), wgrywanie i usuwanie plików, `document-worker`, `ner-service`, `whatsapp-bridge`, `lenie-mcp`, `db`, `compose.nas.yaml`
i `site_rules.json`. W raporcie napisz, który wyjątek zaszedł.
Szczegóły: [test-slots.md](docs/deployment/nas/test-slots.md).

## Obrazy: z GHCR, zapasowo Cloud Build, na końcu lokalny Docker

`nas-deploy.sh` domyślnie bierze obrazy backendu (także `worker` i `cloud-bridge`),
`document-worker`, frontendu, `ner-service`, `lenie-mcp` i `whatsapp-bridge` z GHCR,
gdzie buduje je workflow `Images`. Nie buduj ich lokalnie.

- Przed wdrożeniem wypchnij commit, miej otwarty PR (draft wystarczy) i poczekaj,
  aż przejdą sprawdzenia `Image (...)` (`gh pr checks <nr> --watch`).
- Gdy `ghcr.io` nie odpowiada, skrypt sam buduje obrazy w Google Cloud Build
  (zasoby: `infra/gcloud/images/`). Gdy nie działa GitHub Actions, build w CI pada z przyczyn
  niezależnych od kodu, poprawka jest pilna albo branch nie ma PR, użyj `--cloud-build`
  (PowerShell `-CloudBuild`). Lokalny Docker (`--local-build`) dopiero gdy Cloud Build też
  zawodzi. Napisz w raporcie, której drogi użyłeś i dlaczego. Błąd w kodzie napraw, zamiast
  go tak obchodzić.
- `db` i `app2` skrypt nadal buduje lokalnie.

## Skrypty bash i PowerShell mają te same funkcje

Każdy skrypt operacyjny w `infra/docker/` (`nas-deploy`, `nas-health`) ma wersję
`.sh` i `.ps1` (tak samo `agent-log`), a funkcje obu wersji muszą być **identyczne**. Gwarantuje to
jedna zasada: **logika jest tylko w `.sh`, `.ps1` jest cienkim opakowaniem** —
znajduje Git Bash przez `nas-common.ps1` (`Invoke-NasBashScript`), zamienia
parametry na flagi i oddaje kod wyjścia. W `.ps1` nie wolno pisać własnej logiki
wdrożenia (`docker`, `ssh`, `scp`, `curl`, blokada, preflight, rejestr).

- Nowa funkcja albo flaga: dopisz ją do `.sh`, a w `.ps1` dodaj nazwany parametr
  (`-Nazwa` → `--nazwa`). Nieznane argumenty `.ps1` i tak przekazuje do `.sh`
  bez zmian, więc nic się nie gubi.
- Nowy skrypt `.sh` w `infra/docker/` dostaje opakowanie `.ps1` w tym samym
  commicie.
- Wołanie `bash` z PowerShella trafia na launcher WSL (`System32\bash.exe`) i
  kończy się `execvpe(/bin/bash) failed`: dlatego opakowanie szuka Git Bash.
- Po zmianie któregokolwiek z tych plików uruchom
  `bash infra/docker/test-nas-powershell-parity.sh` (sprawdza, że `.ps1` deleguje
  do `.sh`, nie ma własnej logiki i wysyła tylko istniejące flagi).

## Kilku agentów wdraża na jeden NAS

Domyślnie testuje się w slocie („Test w slocie, produkcja tylko z `main`”); sloty mają
własne blokady i rejestr i nie blokują produkcji. Poniższe zasady dotyczą wdrożeń na
produkcję: z `main` po merge'u oraz z brancha w wyjątkach.

`nas-deploy.sh` prowadzi na NAS rejestr wdrożeń (`lenie-compose/.nas-agents/`,
jeden wpis na branch) obok blokady `.nas-deploy.lock`. Blokada mówi tylko, że ktoś
wdraża w tej chwili; rejestr mówi kto, z jakiego brancha, po co i czy wdrożona
zmiana czeka jeszcze na test użytkownika. Backend, worker i cloud-bridge to jeden
obraz, więc liczą się jako jeden serwis.

- Każde wdrożenie podaj z powodem: `bash ./infra/docker/nas-deploy.sh backend --reason "krótki powód"`.
  Bez `--reason` skrypt ostrzega, a inni agenci nie dowiedzą się, po co to wdrożenie.
- Przed wdrożeniem (lub gdy skrypt zgłasza zajętą blokadę) zobacz, co jest na NAS:
  `bash ./infra/docker/nas-deploy.sh --list-deploys`. Stany wpisu: `deploying`
  (trwa), `deployed` (wdrożone, czeka na test użytkownika), `failed`, `done`
  (użytkownik potwierdził test).
- Zajęta blokada to nie awaria. Przeczytaj powód ze skryptu, poczekaj i ponów
  próbę. Nigdy nie używaj `--force-unlock` bez wyraźnego polecenia użytkownika.
- Jeśli skrypt odmawia, bo inny agent wdrożył ten sam serwis i zmiana czeka na test,
  **nie nadpisuj jej samowolnie**: zgłoś użytkownikowi, czyją zmianę nadpiszesz i
  dlaczego, i dopiero po jego zgodzie ponów z `--ack-overwrite`. Wdrożenie innego
  serwisu (np. `frontend`, gdy tamten wdrożył `backend`) nie jest konfliktem.
- **Kod w `main` nie blokuje.** Wpis `deployed`, którego commit jest w `origin/main`
  (`git merge-base --is-ancestor <commit z wpisu> origin/main`), nie jest już
  zmianą do ochrony: kolejne wdrożenie z brancha scalonego z `origin/main` go
  zawiera. Taki wpis zamknij sam przez `--mark-done=NAZWA` i wdróż, bez pytania
  użytkownika i bez `--ack-overwrite`. Pytaj tylko o wpisy, których commita
  nie ma w `main` (a mój branch go nie zawiera).
  Repo scala PR-y squashem, więc commit brancha testowego (np. `deploy-combo-...`) nie
  jest przodkiem `origin/main`, choć jego PR-y już tam są; skrypt i tak zażąda wtedy
  `--ack-overwrite`. Jeśli wszystkie PR-y z `powod` wpisu mają stan `MERGED`
  (`gh pr view <nr> --json state`), a wdrażasz z `origin/main` zawierającego je, napisz w
  raporcie, że nadpisujesz wpis tylko wersją z `main`, i zapytaj o zgodę jednym zdaniem; po
  zgodzie wdróż z `--ack-overwrite` i zamknij oba wpisy `--mark-done=NAZWA`. Obraz
  identyczny z poprzednim nie odtwarza kontenerów (backend `Up` ze starym czasem to
  normalne): porównaj `sha256sum` plików z kontenera z `git show origin/main:<plik>`.
- Po wdrożeniu twój wpis zostaje jako `deployed`, dopóki użytkownik nie potwierdzi
  testu. Gdy to potwierdzi (albo zmiana trafiła do `main` i jest wdrożona z niego),
  zamknij wpis: `bash ./infra/docker/nas-deploy.sh --mark-done` (własny branch)
  lub `--mark-done=NAZWA` (cudzy wpis z `--list-deploys`). Wpisy starsze niż 24 h
  są ignorowane przy sprawdzaniu konfliktów.
- Przed wdrożeniem scal najnowszy `origin/main` do swojego brancha (reguła na
  górze). W raporcie napisz, że wdrożono z brancha spoza `main`, jeśli tak jest;
  rejestr zapisuje to w polu `in_main`.

## Masowe operacje na Obsidianie

Nie uruchamiaj pełnego `obsidian_reimport` jako jednorazowej migracji na NAS-ie.
Stosuj małe, sekwencyjne partie i kontroluj obciążenie zgodnie z
[procedurą batch backfillu](docs/deployment/nas/obsidian-batch-backfill.md).

## Git worktrees on Windows

Claude Code creates worktrees under `.claude/worktrees/` (and Codex under
`~/.codex/worktrees/`). Claude's `worktree.symlinkDirectories` setting puts
junctions to the main checkout's `backend/.venv`, `backend/.venv_wsl`,
`ner_service/.venv` and `web_interface_react/node_modules` inside each one.
A recursive delete or a plain `git worktree remove` follows these junctions and
either fails ("file in use") or tries to delete the main checkout's
environments.

- Before removing a worktree, unlink every junction with `cmd /c rmdir <link>`
  (this never touches the target). List them with `cmd /c dir /AL /S /B <worktree>`.
  Do not use PowerShell 5.1 `Get-ChildItem -Recurse` for this — it follows
  junctions into the main checkout.
- Then run `git worktree remove --force <path>` (nested worktrees first) and
  `git worktree prune`.
- Remove a task's worktree right after its PR is merged. Close the session that
  uses it first; a live process keeps the directory locked (a leftover Codex
  `app-server-broker.mjs` node process started with the worktree as `--cwd` is
  the usual culprit — stop that one process, not other node processes).
- After the worktree is removed, delete its branch once the PR is merged into
  `main`: confirm with `gh pr view <number> --json state` (must be `MERGED`) or
  `git branch --merged origin/main`, then `git branch -d <branch>` (the safe
  form refuses an unmerged branch) and, if it still exists,
  `git push origin --delete <branch>`.
- Never use `git branch -D`, never delete a branch whose PR is still open or
  unmerged, and never delete `before_claude_code`. In any of those cases ask
  the user first.
- A sandboxed Codex run leaves `backend/.pytest_cache` ACL-locked (owned by the
  `CodexSandbox*` account), after which the worktree cannot be deleted without
  an elevated shell. `backend/` and `ner_service/` set
  `addopts = ["-p", "no:cacheprovider"]` in `pyproject.toml`, so pytest creates
  no cache; do not override it (`-p cacheprovider`) in a worktree. If a cleanup
  is denied anyway, stop and report the path, the owner and the ACL
  (`icacls`, `Get-Acl`); do not change ownership or permissions automatically.
