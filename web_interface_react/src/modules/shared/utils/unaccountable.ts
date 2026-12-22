/**
 * Sentences saying that nobody can be (or was) held to account: time limitation, immunity, pardon or amnesty, a
 * discontinued case, destroyed records. Found by closed rules on the chapter text, nothing stored. It says that the
 * road to accountability is closed, never that somebody is guilty.
 */

/** Up to `count` words between two parts, never across the end of a sentence. */
const gap = (count: number) => `(?:[\\s,–—-]+[\\p{L}\\p{N}]+){0,${count}}?[\\s,–—-]+`;
const CASE = "(?:śledztw|postępowani|dochodzeni|spraw[aęy](?!\\p{L}))\\p{L}*";
const DISCONTINUED = "(?:umorzy|umorzon|umorzeni)\\p{L}*";
const DESTROYED = "(?:usunął|usunęł|usunięt|usunięci|zniszczy|zniszczon|zniszczeni|skasowa|skasowan|spalił|spalon)\\p{L}*";
const RECORDS = "(?:dowod[óy]|dowody|dowodów|akta|akt(?!\\p{L})|dokument|zapisy|zapisów|nagra[nń]|rejestr)\\p{L}*";

const RULES: { reason: string; patterns: string[] }[] = [
  {
    reason: "przedawnienie",
    patterns: [
      `(?:uległ|uległa|uległo|uległy)${gap(3)}przedawnieniu`,
      `przedawni(?:ł|ła|ło|ły|li)(?!\\p{L})`,
      `przedawnion\\p{L}*`,
      `(?:z\\s+powodu|ze\\s+względu\\s+na|z\\s+uwagi\\s+na|wskutek|w\\s+wyniku)\\s+przedawnieni\\p{L}*`,
    ],
  },
  {
    reason: "immunitet",
    patterns: [
      `(?:chroni\\p{L}*|zasłani\\p{L}+\\s+się|objęt\\p{L}+|dzięki|z\\s+powodu|ze\\s+względu\\s+na|korzysta\\p{L}*\\s+z)${gap(2)}immunitet\\p{L}*`,
      `immunitet\\p{L}*${gap(2)}(?:chroni|uniemożliwi)\\p{L}*`,
    ],
  },
  {
    reason: "ułaskawienie lub amnestia",
    patterns: [
      `ułaskawi(?:ł|ła|li|ony|ona|eni|enie|eniu)\\p{L}*`,
      `(?:objęt\\p{L}+|objął|objęła)${gap(2)}amnesti\\p{L}*`,
      `amnesti\\p{L}+${gap(2)}(?:objął|objęła|objęli)`,
      `prawo\\s+łaski`,
    ],
  },
  {
    reason: "umorzenie",
    patterns: [
      `${DISCONTINUED}${gap(5)}${CASE}`,
      `${CASE}${gap(5)}${DISCONTINUED}`,
      `niewykryci\\p{L}+\\s+sprawc\\p{L}*`,
    ],
  },
  {
    reason: "usunięte lub zniszczone dowody",
    patterns: [`${DESTROYED}${gap(8)}${RECORDS}`, `${RECORDS}${gap(5)}${DESTROYED}`],
  },
];

const COMPILED = RULES.map(({ reason, patterns }) => ({
  reason,
  patterns: patterns.map((pattern) => new RegExp(`(?<!\\p{L})${pattern}`, "giu")),
}));

/** "nie uległa przedawnieniu", "zanim się przedawni": the barrier is denied, so there is nothing to report. */
const NEGATION = /(?<!\p{L})(?:nie(?:\s+(?:się|jeszcze))*|zanim(?:\s+\p{L}+){0,2})\s*$/iu;

const reasonsOf = (sentence: string): string[] =>
  COMPILED.filter(({ patterns }) => patterns.some((pattern) =>
    [...sentence.matchAll(pattern)].some((match) =>
      !NEGATION.test(sentence.slice(0, match.index)) && !/(?<!\p{L})nie(?!\p{L})/iu.test(match[0])),
  )).map(({ reason }) => reason);

export interface UnaccountableSentence {
  sentence: string;
  reasons: string[];
}

export const unaccountableSentences = (text: string): UnaccountableSentence[] => {
  // Bold markers and link / image placeholders of the stored Markdown are not part of the quote.
  const plain = text.replace(/\*\*|\s*\[(?:link|img)\d+\]/g, "");
  const sentences = plain.split(/(?<=[.!?…])\s+|\n+/).map((sentence) => sentence.trim()).filter(Boolean);
  return [...new Set(sentences)]
    .map((sentence) => ({ sentence, reasons: reasonsOf(sentence) }))
    .filter((entry) => entry.reasons.length > 0);
};
