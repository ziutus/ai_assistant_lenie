# Budowanie obrazów Docker — propozycje optymalizacji

Status: **propozycja**, nic z tego nie jest wdrożone. Dane i pomiary z 2026-12-23.

## Problem

- Komputer deweloperski: 16 GB RAM, i7-5500U (2 rdzenie, 4 wątki), pracuje na nim kilku agentów.
- Budujemy często: 8 udanych wdrożeń w ciągu 13 godzin; pełne trwa zwykle 2,5–3 min,
  najdłuższe około 5 min, sam frontend około 1 min.
- Docker Desktop bez działających aplikacji: około 1,3 GB zmierzonego working set
  (`vmmem` 0,8 GB, procesy Docker Desktop 0,55 GB). Zarezerwowane (private) około 5 GB.
- WSL ma domyślny limit, czyli połowę RAM (7,7 GB). Jedyna dystrybucja to `docker-desktop`.

## Propozycje

### 1. Limit pamięci WSL

`%UserProfile%\.wslconfig`:

```ini
[wsl2]
memory=5GB
```

Wymaga `wsl --shutdown` i restartu Dockera (przerywa trwające buildy). Ogranicza szczyty,
nie zużycie w bezczynności. Przy zbyt niskim limicie build może zostać zabity; wtedy 6 GB.

### 2. Budowanie w GitHub Actions i GHCR

Repozytorium jest publiczne. Workflow buduje obrazy i wypycha je do GHCR, NAS tylko je pobiera.

Próba (workflow `.github/workflows/images.yml`, trzy obrazy budowane równolegle):

| Obraz | Pusty cache | Po drobnej zmianie kodu |
|---|---|---|
| backend | 73 s | 50 s |
| document-worker | 93 s | 53 s |
| frontend | 110 s | 69 s |

Cały przebieg z cache: 77 s. Obraz backendu ma 808 MB, z czego 613 MB to warstwa, która nie
zmienia się przy zmianie samego kodu.

Pobranie z GHCR na NAS (obrazy publiczne, kolejno, bez restartu kontenerów):

| Obraz | Pierwsze pobranie | Po drobnej zmianie kodu |
|---|---|---|
| backend | 90 s | 6 s |
| document-worker | 68 s | 6 s |
| frontend | 29 s | 2 s (brak nowych warstw) |

Zmiana próbna we frontendzie była komentarzem, który znika przy minifikacji, więc dla
frontendu 2 s nie oddaje realnej zmiany. Obciążenie NAS wzrosło w trakcie pobierania
z około 0,5 do 4,4. Niezmierzone: czas po zmianie zależności i sam restart kontenerów.

Te obrazy są domyślnym źródłem wdrożeń, lokalny build to `nas-deploy.sh --local-build`
([NAS_Deployment.md](../../CICD/NAS_Deployment.md)).

Wady: zależność od GitHuba i internetu, wdrożyć można tylko wypchnięty kod. Lokalny build
zostaje jako wyjście awaryjne.

Próba: sam workflow publikujący backend i frontend, bez zmiany sposobu wdrażania, żeby
zmierzyć czasy. Dopiero potem zmiany w `nas-deploy.sh` i `compose.nas.yaml`.

### 3. Docker Engine w WSL zamiast Docker Desktop

Ubuntu w WSL z samym `dockerd`. Oszczędza procesy Docker Desktop (do około 0,55 GB);
maszyna wirtualna WSL zostaje. Do sprawdzenia przed przejściem:

- `nas-deploy.sh` woła `docker` z Git Bash, więc potrzebny jest klient Windows z kontekstem
  wskazującym silnik w WSL albo uruchamianie buildów wewnątrz WSL;
- `insecure-registries` dla rejestru NAS trzeba przenieść do `daemon.json` w WSL;
- lokalny `docker compose` i montowanie katalogów z dysku Windows;
- Docker Desktop i silnik w dystrybucji WSL mogą się gryźć, więc Desktop trzeba usunąć;
  lokalne obrazy i wolumeny (w tym baza) wymagają wcześniejszego eksportu.

### 4. `wslc` — kontenery wbudowane w WSL

[WSL containers](https://learn.microsoft.com/en-us/windows/wsl/wsl-container) (`wslc.exe`)
buduje i uruchamia kontenery linuksowe bez Docker Desktop. Wymaga WSL 2.9.3+; na komputerze
jest 3.0.5 i `wslc.exe` już jest. Nadal działa na maszynie wirtualnej WSL, więc oszczędza
narzut Docker Desktop, nie samą maszynę. Ustawienia `.wslconfig` go nie dotyczą
([osobna konfiguracja](https://learn.microsoft.com/en-us/windows/wsl/wsl-container-settings)).

Próba: obraz frontendu z kopii `main`, bez wypychania, przy działającym w tle Docker Desktop.

| Build | Czas | Maszyna `wslc` (szczyt working set) | Najmniej wolnego RAM |
|---|---|---|---|
| pierwszy | 152 s | 3,65 GB | 2,0 GB |
| po zmianie jednego pliku źródłowego | 52 s | 3,74 GB | 1,9 GB |

Po 90 s bezczynności maszyna `wslc` wyłączyła się i oddała pamięć (wolne 5,7 GB).
Build z katalogu worktree kończy się błędem na junction `node_modules`
(`readlink ... operation not permitted`), więc potrzebny byłby czysty katalog kontekstu.

Do sprawdzenia przed przejściem: build backendu, wypchnięcie obrazu do rejestru NAS po HTTP
(`wslc push` nie ma opcji dla rejestru bez TLS) i zmiany w `nas-deploy.sh` (dziś woła `docker`). Przy lokalnym budowaniu to lepszy kandydat do próby niż punkt 3,
bo nie wymaga usuwania Docker Desktop.

### Odrzucone albo mało przydatne

- **Budowanie na NAS** (Celeron J3455, 7,6 GB RAM widziane przez system, działa produkcja).
- **Podman, Rancher Desktop** — też wymagają maszyny WSL2, więc nie spodziewam się dużej
  oszczędności względem punktu 3 (niezmierzone).

## Hooki git (nie są wąskim gardłem)

Zmierzone na małym commicie: `git commit` z hookami 4,4 s, `git push` 11 s (w tym skan
historii TruffleHog 5,6 s). Czasy hooków nie są nigdzie logowane.

## Zalecana kolejność

1 (mały koszt), potem próba z punktu 2. Po próbie z punktu 4 zostajemy na razie przy Docker
Desktop: `wslc` działa, ale w szczycie builda bierze około 3,7 GB. Warto do niego wrócić,
jeśli lokalne budowanie zostanie podstawowym sposobem; punkt 3 dopiero, gdy `wslc` nie
wystarczy.
