# CHANGELOG

## [1.0.68] - 2026-12-24
### Zmienione
- „Paywall: Tak” automatycznie zaznacza „Wymaga zalogowania do źródła” (pole można odznaczyć ręcznie).

## [1.0.67] - 2026-12-24
### Dodane
- Ustawienie „Domyślnie zapisuj w”: NAS (z zapasem w Google Cloud, jak dotąd) albo od razu Google Cloud.

## [1.0.66] - 2026-12-24
### Zmienione
- Zapasowy adres, gdy NAS jest niedostępny, to bufor w Google Cloud zamiast AWS. Po aktualizacji trzeba w Ustawieniach wkleić klucz API Google Cloud; stary klucz AWS nie jest używany.

## [1.0.65] - 2026-12-12
### Dodane
- Transkrypcja Spotify przekazuje identyfikator audycji, aby dopasować kanał źródła wiedzy i automatycznie oznaczyć płatne materiały.

## [1.0.64] - 2026-12-12
### Zmienione
- Transkrypcja Spotify: „Wymaga zalogowania do źródła” zaznacza się automatycznie.

## [1.0.63] - 2026-12-12
### Zmienione
- Odcinek Spotify: pod transkrypcją widać liczbę pobranych rozdziałów, a „Lista rozdziałów” pokazuje je wszystkie (do 15 wierszy).

## [1.0.62] - 2026-12-12
### Dodane
- Transkrypcja odcinka podcastu ze Spotify (`open.spotify.com/episode/…`): wtyczka otwiera zakładkę „Transcript”, czyta całą transkrypcję z rozdziałami i wysyła ją jako dokument `movie` (autor = nazwa podcastu, data publikacji, lista rozdziałów). Wymaga NAS.

## [1.0.61] - 2026-10-13
### Naprawione
- Wynik wysyłki (sukces i błąd, np. HTTP 401 „NAS odrzucił autoryzację") jest pokazywany w popupie pod przyciskiem zamiast przez `alert()`. Na telefonie (Kiwi) `alert()` się nie wyświetlał i blokował reset przycisku, przez co wtyczka wisiała na „Wysyłam...". Przycisk wraca do „Wyślij" przed pokazaniem wyniku.

## [1.0.60] - 2026-09-21
### Dodane
- Lokalne pobieranie listy członków grupy Facebooka (`facebook.com/groups/<id>/members/`): przycisk „Pobierz listę członków grupy" przewija stronę wewnątrz karty (content script, nie sterowanie z zewnątrz — wirtualizowana lista FB nie doładowuje się pod automatyzacją przeglądarki), z licznikiem zebranych osób na żywo. Każdy wiersz członka wymaga własnego linku `/groups/<id>/user/<id>/` — osoby wspomniane tylko jako „wspólny znajomy" w opisie cudzego wiersza nie trafiają na listę. Wynik (nazwa, ID, link do profilu) można skopiować jako JSON albo pobrać jako plik `.json`/`.csv`; dane zostają lokalnie, nic nie jest wysyłane do backendu.
### Dodane
- Opcjonalny import załadowanych komentarzy LinkedIn z autorami (nazwa + link do profilu), znacznikiem czasu, linkami w treści i kontekstem odpowiedzi (do kogo). Osobny edytowalny podgląd pozwala usunąć wybrane wypowiedzi przed wysłaniem; komentarze trafiają do dokumentu jako osobna sekcja pod treścią posta.
- Jawne zastąpienie treści istniejącego wpisu LinkedIn przez `replace_social_post` w backendzie NAS. Zachowuje metadane, usuwa stare wektory i podsumowanie, wymaga ponownej analizy. Bez automatycznego fallbacku tej operacji do AWS.

### Zmienione
- Ekstraktor komentarzy i treści posta LinkedIn przepisany pod nowy, sterowany serwerowo interfejs LinkedIn (brak klas `comments-comment-*`; komentarz to `componentkey="CommentComponentReference_urn:li:comment:(urn:li:activity:<ID>,…)"`, treść w `[data-testid="expandable-text-box"]`). Stare selektory zostawiono jako gałąź zapasową dla starego UI.
- Zakres komentarzy do wpisu wymuszany przez identyfikator aktywności w `componentkey` — komentarze z rekomendowanych/osadzonych wpisów są odrzucane; zduplikowane renderowania tego samego komentarza są scalane.
- Odpowiedzi rozpoznawane po wcięciu awatara (w nowym UI nie są zagnieżdżone w DOM); podgląd zawsze podaje liczbę pobranych wypowiedzi i ostrzega, że to tylko fragment dyskusji, gdy wpis ma więcej komentarzy niż załadowano.
- Opcja „Uzupełnij brakujący surowy HTML" jest ukrywana dla postów social i e-maili (nie dotyczy ich), zamiast być pokazywana jako wyszarzona — myliła się z kontrolką dołączania komentarzy.

## [1.0.57] - 2026-08-31
### Dodane
- Gdy dodawana strona istnieje już w bazie jako sam link (HTTP 409), wtyczka automatycznie promuje ją do pełnego dokumentu `webpage`, wysyłając przechwycony HTML — zamiast kończyć komunikatem „Dokument jest już w bazie". Działa też dla `webpage` bez treści (odzysk po nieudanym pobraniu strony za logowaniem).

## [1.0.56] - 2026-08-27
### Dodane
- Po wysłaniu popup podaje docelową instancję (`NAS` albo `AWS`) oraz ID dokumentu zwrócone przez API.
- Endpoint AWS zwraca teraz również `document_id` (identyfikator rekordu DynamoDB), zachowując dotychczasowe `submission_id`.

## [1.0.55] - 2026-08-14
### Poprawione
- Ekstrakcja postów Facebooka i LinkedIn odcina teraz treść posta na granicy paska reakcji/komentarzy (liczniki reakcji, „Most relevant"/„Najtrafniejsze", akcje Like/Comment/Share itp.) dla wszystkich ścieżek ekstrakcji, nie tylko dla dotychczasowego fallbacku — wcześniej pierwszy komentarz potrafił trafić do treści posta.

## [1.0.54] - 2026-08-12
### Added
- Import Gmaila zapisuje obrazy z treści wiadomości (adresy URL, znaczniki `[imgN]`, piksele śledzące są pomijane) — czytnik pokazuje je inline.
- Linki `click.kit-mail*.com` (Kit/ConvertKit) są rozpakowywane lokalnie tak samo jak inne przekierowania newsletterowe.

## [1.0.51] - 2026-08-12
### Fixed
- Wydanie naprawiające import Gmaila z datą wysłania wiadomości.

## [1.0.50] - 2026-08-12
### Fixed
- Naprawiono błąd importu Gmaila wywołany przy odczycie daty wysłania wiadomości.

### Added
- Import Gmaila odczytuje datę wysłania aktualnie importowanej wiadomości i zapisuje ją jako datę publikacji dokumentu.

## [1.0.49] - 2026-08-11
### Fixed
- Gmail messages opened from `#search/<query>/<message-id>` are recognized as e-mail, so their extracted content is shown in the editable preview and keeps a stable Gmail identity on send.

## [1.0.48] - 2026-08-11
### Fixed
- Gmail capture again returns the extracted body; a sender-address variable was scoped inside the Gmail branch and caused the injected extractor to fail before returning its result.
- The version shown in the popup now matches the manifest.

## [1.0.47] - 2026-08-11
### Fixed
- Import Gmaila zachowuje podziały akapitów i list widoczne w Gmailu, jednocześnie redukując newsletterowe wiersze-spacery.

## [1.0.46] - 2026-08-11
### Fixed
- Import Gmaila usuwa również wiersze zawierające wyłącznie newsletterowe spacje i znaki niewidoczne.

## [1.0.45] - 2026-08-11
### Fixed
- Import Gmaila usuwa puste wiersze wynikające z układu HTML wiadomości.

## [1.0.44] - 2026-08-11
### Added
- Linki widoczne w importowanej wiadomości Gmail są zapisywane jako `etykieta (URL)`.
- Przekierowania Gmaila są rozpakowywane lokalnie, bez otwierania linków.

## [1.0.43] - 2026-08-11
### Added
- Pilot importu pojedynczej otwartej wiadomości Gmail jako dokumentu `email`.
- Wysyłana jest wyłącznie widoczna treść wiadomości, bez HTML Gmaila i interfejsu skrzynki.

Wszystkie istotne zmiany w tym projekcie będą udokumentowane w tym pliku.

Format zgodny z [Keep a Changelog](https://keepachangelog.com/) i semantycznym wersjonowaniem [Semantic Versioning](https://semver.org/).

## [1.0.42] - 2026-07-29
### Poprawione
- Identyfikator `external_uuid` jest generowany wyłącznie kryptograficznie bez fallbacku `Math.random()`.

## [1.0.41] - 2026-07-29
### Poprawione
- Błędy autoryzacji wskazują teraz, czy odrzucił je NAS czy AWS, oraz które pole klucza należy sprawdzić.

## [1.0.40] - 2026-07-29
### Dodane
- W sieci lokalnej rozszerzenie preferuje NAS (`192.168.200.7:5055`), a poza nią używa AWS jako fallbacku.
- Ustawienia przechowują osobno adres NAS i adres AWS.
- Klucze uwierzytelniające NAS i AWS są przechowywane osobno.
- Dodano uprawnienia hosta dla lokalnego API NAS i AWS API Gateway.

## [1.0.38] - 2026-07-28
### Zmienione
- Diagnostyka została przeniesiona do osobnej zakładki popupu.

## [1.0.37] - 2026-07-28
### Poprawione
- Fallback LinkedIna nie pobiera już pierwszego komentarza jako treści głównego posta.
- Ekstrakcja kończy się przy znaczniku `… more` lub bloku reakcji.

## [1.0.36] - 2026-07-28
### Zmienione
- Język strony wybiera się z menu `pl`, `en` albo `inne`.
- Po wybraniu `inne` pojawia się dodatkowe pole na kod/nazwę języka.
- Dla postów społecznościowych język interfejsu serwisu nie nadpisuje wyboru użytkownika.

## [1.0.35] - 2026-07-28
### Poprawione
- Dodano fallback ekstrakcji dla stron LinkedIna, które renderują post wyłącznie w `body.innerText`.

## [1.0.34] - 2026-07-28
### Poprawione
- Rozszerzono ekstrakcję postów LinkedIn o dodatkowe kontenery, selektory i metadane strony.
- Diagnostyka pokazuje teraz strukturę DOM istotną dla importu LinkedIna.

## [1.0.33] - 2026-07-28
### Dodane
- Panel diagnostyczny popupu z informacjami o rozpoznaniu URL i ekstrakcji posta.
- Możliwość skopiowania raportu diagnostycznego bez klucza API.

## [1.0.32] - 2026-07-28
### Dodane
- Automatyczne rozpoznawanie i ekstrakcja pojedynczych postów LinkedIn.
- Platforma posta (`facebook` lub `linkedin`) jest przekazywana do backendu i zapisywana w dokumencie.
- Posty LinkedIn, podobnie jak Facebooka, są oznaczane jako wymagające zalogowania.

## [1.0.31] - 2026-07-28
### Poprawione
- Numer wersji wyświetlany w popupie jest zgodny z wersją manifestu.

## [1.0.27] - 2026-07-28
### Dodane
- Automatyczne rozpoznawanie adresów pojedynczych postów Facebooka.
- Typ `social_media_post` oraz edytowalne pole treści posta.
- Próba wyodrębnienia treści i autora posta bez importowania komentarzy oraz HTML Facebooka.
- Ręczne uzupełnienie treści, gdy Facebook nie udostępni jej w DOM.

## [1.0.28] - 2026-07-28
### Poprawione
- Ekstrakcja posta czeka na hydrację DOM Facebooka.
- Dodano bezpieczny fallback do widocznego kontenera treści posta, gdy link posta nie znajduje się w DOM.

## [1.0.29] - 2026-07-28
### Dodane
- Pole `requires_login`, niezależne od `paywall`.
- Dla postów Facebooka pole jest domyślnie zaznaczone i wysyłane do backendu.

## [1.0.30] - 2026-07-28
### Poprawione
- Automatyczne rozpoznawanie starszego formatu Facebooka `permalink.php?story_fbid=...`.

## [1.0.26] - 2026-07-20
### Zmienione
- Ponowne dodanie URL jest rozpoznawane jako duplikat zamiast tworzyć kolejny dokument.
- Duplikaty są wykrywane po znormalizowanym adresie (m.in. bez fragmentów i parametrów śledzących).
- „Odśwież istniejący dokument” zastąpiono bezpieczną operacją uzupełnienia brakującego surowego HTML, bez ręcznego podawania ID.

## [1.0.25] - 2026-07-18
### Dodane
- Tryb „Odśwież istniejący dokument” wysyłający aktualny, wyrenderowany HTML strony wraz z ID dokumentu Lenie.

## [1.0.24] - 2026-07-14
### Dodane
- Lista źródeł (Source) pobierana dynamicznie z backendu (`GET /sources?active=1`) zamiast 4 zaszytych opcji; zaszyte opcje pozostają jako fallback offline (dodatkowo cache w `chrome.storage.local`)
- Opcja „+ Dodaj nowe źródło…" w dropdownie — tworzy źródło przez `POST /sources`
- Zapamiętywanie ostatnio wybranego źródła (`chrome.storage.sync.lastSource`)

## [1.0.23] - 2026-02-20
### Zmienione
- Zaktualizowano domyślny URL endpointu API na skonsolidowaną bramkę api-gw-app (endpoint /url_add przeniesiony do głównej bramki)

## [1.0.22] - 2025-08-29
### Zmienione
- usunięto pola do AI summary i AI correction. To będzie robionie automatycznie w backend.

## [1.0.21] - 2025-08-29
### Zmienione
- Zaktualizowano adres API GW endpoint

## [ 1.0.20] - 2025-08-29
### Zmienione
- Pole token pozwala podejrzeć wartość tokena, jesteś wstanie sprawdzić czy jest poprawny

## [1.0.19] - 2025-08-29
### Zmienione
- Zaktualizowano adres API GW endpoint
- Pole token jest teraz typu password

## [1.0.18] - 2025-08-29
### Zmienione
- Podział na taby, gdzie pierwsza zakładka zawiera menu do dodawania stron, a druga to ustawienia


## [1.0.17] - 2025-01-19
### Dodano
- Dodano informacje o problemach na API GW, do tej chwili wtyczna niezależnie od odpowiedzi z API GW, 
  zawsze informowała, że strona została dodana do systemu.


## [1.0.16] - 2025-01-19
### Dodano
- Dodano obsługę automatycznego wykrywania języka strony.
