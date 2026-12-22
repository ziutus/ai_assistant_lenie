const { test } = require('node:test');
const assert = require('node:assert/strict');
const { JSDOM } = require('../../web_interface_react/node_modules/jsdom');
const { parseSpotifyTranscript } = require('../spotify-transcript');
const vm = require('node:vm');
const fs = require('node:fs');
const path = require('node:path');

const marker = (time, title) => `<div><div><button><div><span>${time}</span></div></button>${title ? `<span>${title}</span>` : ''}</div></div>`;
const sentence = text => `<div><span dir="auto">${text}</span></div>`;
const panel = rows => new JSDOM(`<div id="transcript-panel">${rows}</div>`).window.document.getElementById('transcript-panel');

test('chapters become headings, time markers split paragraphs, times stay out of the text', () => {
  const result = parseSpotifyTranscript(panel(
    '<div><span>This transcript was generated automatically.</span></div>'
    + marker('0:10', 'Wstęp') + sentence('Dzień dobry.') + sentence('Witam Państwa.')
    + marker('0:27') + sentence('Drugi akapit.')
    + marker('1:34:37', 'Kaliningrad') + sentence('Trzeci.')
  ));
  assert.equal(result.text, '## Wstęp\n\nDzień dobry. Witam Państwa.\n\nDrugi akapit.\n\n## Kaliningrad\n\nTrzeci.');
  assert.equal(result.chapterList, '0:10 Wstęp\n1:34:37 Kaliningrad');
  assert.equal(result.sentenceCount, 4);
});

test('a missing panel gives an empty result', () => {
  assert.deepEqual(parseSpotifyTranscript(null), { text: '', chapterList: '', sentenceCount: 0 });
});

for (const href of ['/show/abc123?si=tracking', 'https://open.spotify.com/show/abc123', null]) {
  test(`collects optional show id from the episode show link: ${href}`, async () => {
    const dom = new JSDOM(`<main><h1>Episode</h1>${href ? `<a href="${href}">Podcast</a>` : ''}</main>
      <button id="transcript-tab" aria-selected="true"></button>
      <div id="transcript-panel">${sentence('Hello world.')}</div>`, { url: 'https://open.spotify.com/episode/episode1' });
    const context = vm.createContext({
      document: dom.window.document, location: dom.window.location,
      setTimeout: callback => callback(), fetch: async () => ({ text: async () => '' }),
    });
    vm.runInContext(fs.readFileSync(path.join(__dirname, '../spotify-transcript.js'), 'utf8'), context);
    const result = await vm.runInContext('collectSpotifyTranscript()', context);
    assert.equal(result.showId, href ? 'abc123' : '');
    assert.equal(result.show, href ? 'Podcast' : '');
    assert.equal(result.url, 'https://open.spotify.com/episode/episode1');
    assert.equal(result.text, 'Hello world.');
    dom.window.close();
  });
}
