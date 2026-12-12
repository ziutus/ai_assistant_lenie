const { test } = require('node:test');
const assert = require('node:assert/strict');
const { JSDOM } = require('../../web_interface_react/node_modules/jsdom');
const { parseSpotifyTranscript } = require('../spotify-transcript');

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
