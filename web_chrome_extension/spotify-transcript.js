// Transcript of a Spotify podcast episode (open.spotify.com/episode/<id>).
//
// Spotify renders the whole transcript into #transcript-panel but hides
// off-screen rows with content-visibility, so innerText returns only a fragment.
// Everything here reads textContent. Row kinds inside the panel:
//   time marker            div > div > button
//   time + chapter title   div > div > button + span
//   sentence               div > span[dir]
//   disclaimer             div > span            (skipped)

// Returns the transcript as "## Chapter" sections with one paragraph per time
// marker (stored transcripts carry no timestamps), plus the chapter list in the
// "m:ss Title" form the backend understands.
function parseSpotifyTranscript(panel) {
  const blocks = [];
  const chapters = [];
  let sentences = [];
  let sentenceCount = 0;
  const flush = () => {
    if (sentences.length) blocks.push(sentences.join(' '));
    sentences = [];
  };

  for (const row of panel ? panel.children : []) {
    const button = row.querySelector('button');
    if (button) {
      flush();
      const time = button.textContent.trim();
      const title = [...button.parentElement.children]
        .filter(element => element !== button && element.tagName === 'SPAN')
        .map(element => element.textContent.replace(/\s+/g, ' ').trim())
        .join(' ').trim();
      if (title) {
        chapters.push(`${time} ${title}`);
        blocks.push(`## ${title}`);
      }
      continue;
    }
    const sentence = row.querySelector('span[dir]')?.textContent.replace(/\s+/g, ' ').trim();
    if (!sentence) continue;
    sentences.push(sentence);
    sentenceCount += 1;
  }
  flush();

  return { text: blocks.join('\n\n'), chapterList: chapters.join('\n'), sentenceCount };
}

// Injected into the episode tab after this file: opens the Transcript tab if
// needed, waits until the rows stop arriving and returns text with metadata.
async function collectSpotifyTranscript() {
  const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
  const episodeId = location.pathname.match(/\/episode\/([A-Za-z0-9]+)/)?.[1];
  if (!episodeId) return { error: 'To nie jest strona odcinka Spotify.' };

  let tab = null;
  for (let attempt = 0; attempt < 20 && !tab; attempt++) {
    tab = document.getElementById('transcript-tab');
    if (!tab) await pause(250);
  }
  if (!tab) return { error: 'Ten odcinek nie ma zakładki z transkrypcją (albo strona jeszcze się ładuje).' };
  if (tab.getAttribute('aria-selected') !== 'true') tab.click();

  let parsed = { sentenceCount: 0 };
  let previous = -1;
  for (let attempt = 0; attempt < 30; attempt++) {
    await pause(400);
    parsed = parseSpotifyTranscript(document.getElementById('transcript-panel'));
    if (parsed.sentenceCount && parsed.sentenceCount === previous) break;
    previous = parsed.sentenceCount;
  }
  if (!parsed.sentenceCount) return { error: 'Nie udało się odczytać transkrypcji. Otwórz zakładkę „Transcript” i spróbuj ponownie.' };

  // The page shows relative dates only ("Friday"); the embed page of the same
  // origin carries the exact one. Optional: the import works without it.
  let publishedOn = '';
  try {
    const embed = await fetch(`/embed/episode/${episodeId}`, { credentials: 'omit' }).then(response => response.text());
    publishedOn = embed.match(/"releaseDate":\s*\{\s*"isoString":\s*"(\d{4}-\d{2}-\d{2})/)?.[1] || '';
  } catch (_) {}

  return {
    ...parsed,
    publishedOn,
    url: `https://open.spotify.com/episode/${episodeId}`,
    // The document title follows the player, so read the page heading instead.
    title: document.querySelector('main h1')?.textContent.trim() || '',
    show: document.querySelector('main a[href*="/show/"]')?.textContent.trim() || '',
    showId: document.querySelector('main a[href*="/show/"]')?.getAttribute('href')?.match(/\/show\/([A-Za-z0-9]+)(?:[/?#]|$)/)?.[1] || '',
    // The <html lang> is the interface language, not the episode's.
    language: (parsed.text.match(/[ąćęłńśźż]/gi)?.length || 0) > parsed.text.length * 0.01 ? 'pl' : 'en',
  };
}

if (typeof module !== 'undefined') module.exports = { parseSpotifyTranscript };
