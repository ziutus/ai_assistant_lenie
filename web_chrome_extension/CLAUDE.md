# Browser Extension — CLAUDE.md

Chrome/Kiwi browser extension for capturing webpages and sending them to the Lenie AI backend. No build step — load unpacked directly from this folder.

**Version**: 1.0.68 | **Manifest**: v3

Operational rules (phone distribution folder on Google Drive — always upload the latest version there) live in [AGENTS.md](AGENTS.md); they are imported here:

@AGENTS.md

## Directory Structure

```
web_chrome_extension/
├── manifest.json          # Extension manifest (permissions, icons, popup)
├── popup.html             # Popup UI (2 tabs: Add + Settings)
├── spotify-transcript.js  # Spotify episode transcript extractor
├── popup.js               # All extension logic (extraction, API calls, storage)
├── bootstrap.min.css      # Bootstrap styling (local, no CDN)
├── icon16.png             # Toolbar icon 16x16
├── icon48.png             # Extension page icon 48x48
├── icon128.png            # Chrome Web Store icon 128x128
├── README.md              # Documentation (Polish)
├── CHANGELOG.md           # Version history
└── .gitignore             # Excludes .idea/
```

## Features

1. **URL capture** — grabs current page URL from the active tab
2. **Metadata extraction** — auto-detects title (`document.title`), description (`<meta name="description">`), language (`<html lang>` or `navigator.language`)
3. **Content extraction** — captures full page text (`innerText`) and HTML (`outerHTML`) via `chrome.scripting.executeScript()`
4. **Content type classification** — `webpage` (default), `link`, `youtube`, `movie`
5. **YouTube detection** — auto-switches type to `youtube` when URL matches `youtube.com/watch`, shows chapter list field
6. **Social media post capture** — auto-switches type to `social_media_post` for Facebook or LinkedIn post URLs, presents editable post text, sends `social_platform`, and does not send service HTML. LinkedIn optionally includes loaded comments through `linkedin-comments.js`, in a separate editable preview appended to the document as its own section. Explicit `replace_social_post` updates an existing LinkedIn capture on NAS only; it invalidates old vectors/summary and requires a new analysis. New captures with comments also support the cloud fallback.

   `linkedin-comments.js` targets LinkedIn's current server-driven UI: a comment is `div[componentkey^="CommentComponentReference_urn:li:comment:(urn:li:activity:<ACT>,"]` (the activity id scopes the capture and rejects embedded/recommended posts; the same comment renders 2-3×, deduped by comment id), its body is `[data-testid="expandable-text-box"]` (`textContent`, so the `…more` clamp toggle doesn't truncate it), and replies — not DOM-nested — are told apart by avatar indent. Member/hashtag mentions keep their text but drop their URL. The pre-`componentkey` `.comments-comment-*` DOM is a fallback branch. The popup's own LinkedIn post-text extraction also prefers the non-comment `expandable-text-box` so the post is not confused with a long comment. Tests: `node --test web_chrome_extension/tests/*.test.cjs` (jsdom from `web_interface_react/node_modules`).
7. **Gmail message capture** — auto-switches type to `email` for an open Gmail message, extracts the most recently expanded message body and its sent date, preserves visible links as `label (URL)` (including locally unwrapped Gmail redirects), and sends it as plain text under a stable `gmail://` identity without Gmail HTML or inbox access
7. **Source tracking** — dropdown loaded from `GET {apiBase}/sources?active=1` (apiBase = serverUrl minus the `/url_add` suffix), with a "+ Dodaj nowe źródło…" option that creates a source via `POST /sources`. Last selection persisted (`chrome.storage.sync.lastSource`); fetched list cached in `chrome.storage.local.sourcesCache`. Offline / endpoint without `/sources` (cloud gateway) → cache, then the 4 hardcoded fallback options in popup.html
8. **Paywall flag** — boolean Yes/No radio buttons; choosing Yes also ticks "requires login" (still editable)
9. **Notes & chapters** — free-text note field, chapter list (visible for YouTube only)
10. **Facebook group members capture** — on a `facebook.com/groups/<id>/members/` tab, an extra "Pobierz listę członków grupy" section appears (independent of `type`, no submission to the backend). `facebook-group-members.js` splits into a pure `parseFacebookGroupMembers(groupId, root)` (only `a[href*="/groups/<id>/user/<numeric_id>/"]` rows count as members — a name mentioned only as a mutual-friend caption inside another row's description has no such link of its own and is never picked up; dedup by numeric id across repeated sections) and an async `collectFacebookGroupMembers()` driver, injected into the tab via `chrome.scripting.executeScript` (popup.js first loads the file with `files:` so the driver can call the sibling parser from the same isolated world, then invokes `func: collectFacebookGroupMembers`). The driver scrolls in real steps with a delay between them — not a single jump — because FB's virtualized member list does not reliably lazy-load under an outside-driven (CDP/automation) scroll or a one-shot `scrollTo`, only under repeated in-page scroll events; it stops after 5 steps with no new members/height growth, or once the bottom is reached, and reports live progress to the popup via `chrome.runtime.sendMessage`. Result (`name`, `fb_id`, `profile_url`) can be copied as JSON or downloaded as `.json`/`.csv` — purely local, for manual review/import, nothing is sent over the network. Tests: `node --test web_chrome_extension/tests/*.test.cjs` (only the pure parser is unit-tested; the scroll loop needs manual QA on a real group page).

11. **Spotify episode transcript** — on `open.spotify.com/episode/<id>` the type switches to `movie` and `spotify-transcript.js` is injected (`files:`, then `func: collectSpotifyTranscript`): it opens the Transcript tab, waits for the rows to stop arriving and returns `## chapter` sections (one paragraph per time marker, no timestamps), the `m:ss Title` chapter list, show name (sent as `byline`) and the release date (read from the same-origin `/embed/episode/<id>` page). The rows outside the viewport use `content-visibility`, so only `textContent` returns the whole transcript — never `innerText`. Sent with the canonical episode URL, without HTML, NAS only, with "requires login" ticked (the transcript was not offered to an anonymous visitor). The DOM is Spotify's, so a redesign breaks it first in `parseSpotifyTranscript()`; tests `tests/spotify-transcript.test.cjs`. The show link also supplies `showId`, sent as `channel_external_id` only for Spotify transcripts to match a source channel and inherit its paid flag.

## Popup UI

Two-tab interface (~500px wide):

| Tab | Content |
|-----|---------|
| **Dodaj** (Add) | Form: title, description, note, type, source, paywall, language, chapter list, Send button |
| **Ustawienia** (Settings) | Default save target, separate NAS/Google Cloud API keys (password fields with visibility toggle), NAS URL, Google Cloud URL |

## API Communication

| Property | Value |
|----------|-------|
| **Default endpoint** | `https://ingest-e06dv4as.ew.gateway.dev/url_add` (Google Cloud; fallback or default target, see `defaultTarget`) |
| **Method** | `POST` |
| **Auth header** | `x-api-key` |
| **Content-Type** | `application/json` |

### Request Payload

```json
{
  "url": "https://example.com/article",
  "title": "Page Title",
  "text": "Full page text (innerText)",
  "html": "Full page HTML (outerHTML)",
  "language": "pl",
  "type": "webpage",
  "source": "own",
  "paywall": false,
  "note": "User note",
  "chapter_list": ""
}
```

The endpoint corresponds to `/url_add` in `backend/server.py` (Docker/K8s) or the `ingest-url-add` function (`infra/gcloud/ingest/url_add.py`).

### Error Handling

- Validates that at least one endpoint has both a URL and its API key before sending
- Shows alert with HTTP status and error message on failure
- Button disabled with "Wysyłam..." (Sending...) text during request
- On success, the popup states the destination instance (NAS/Google Cloud) and returned document ID, then auto-closes after 500ms

## Permissions

| Permission | Reason |
|------------|--------|
| `storage` | Persist NAS/Google Cloud API keys and server URLs in `chrome.storage.sync` |
| `activeTab` | Access the currently viewed tab |
| `tabs` | Query tab URL and title |
| `scripting` | Inject content extraction scripts into pages |

CSP: `script-src 'self'; style-src 'self' 'unsafe-inline'; object-src 'self'`

## Storage

Uses `chrome.storage.sync` (encrypted by Chrome, synced across profiles):
- `nasApiKey` — NAS API authentication key
- `cloudApiKey` — Google Cloud API Gateway key
- `localServerUrl` — NAS endpoint URL (full `/url_add` URL)
- `cloudServerUrl` — Google Cloud endpoint URL (full `/url_add` URL); the old `awsApiKey`/`serverUrl` values are ignored
- `defaultTarget` — `nas` (default: NAS, Google Cloud when it is unreachable) or `gcp` (post straight to Google Cloud, no NAS probe; Spotify transcripts and `operation` requests still use the NAS)
- `lastSource` — last selected source (restored on popup open)

Uses `chrome.storage.local`:
- `sourcesCache` — last successfully fetched active source names (offline fallback)

## Installation

No build step required. Load as unpacked extension:

1. Open `chrome://extensions/`
2. Enable **Developer mode** (top right)
3. Click **Load unpacked**
4. Select the `web_chrome_extension/` folder

Works on **Chrome** (desktop) and **Kiwi Browser** (Android, Chrome-compatible).

## Data Flow

1. `DOMContentLoaded` → load saved settings, query active tab, detect YouTube, extract metadata
2. User fills in form fields (most pre-populated)
3. Click **Wyślij** (Send) → extract page text+HTML via `chrome.scripting.executeScript()`
4. Build JSON payload → POST to server with `x-api-key` header
5. Success → close popup; Error → show alert with details
