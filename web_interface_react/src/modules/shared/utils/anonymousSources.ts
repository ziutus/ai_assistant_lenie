/**
 * Sentences in which an informant is not named ("dwoje anonimowych urzędników", "osoby zaznajomione z rozmowami").
 * Such a mention has no organization or publication to hang on, so it is found by these rules on the chapter text
 * itself. "Anonimowy" alone is not enough (anonymous donors, an anonymous system): an informant has to be meant.
 */

const INFORMANT =
  "(?:urzędni[kcź]|źród(?:ło|ła|eł)|rozmówc|przedstawiciel|informator|dyplomat|oficjel|funkcjonariusz|oficer|pracowni[kc]|doradc|świadk|świadek)\\p{L}*";
const HIDDEN = "(?:anonimow|nieujawnion|niewymienion)\\p{L}*";
/** Up to `count` words between two parts, never across the end of a sentence. */
const gap = (count: number) => `(?:[\\s,–—-]+\\p{L}+){0,${count}}?[\\s,–—-]+`;

const PATTERNS = [
  `${HIDDEN}${gap(3)}${INFORMANT}`,
  `${INFORMANT}${gap(8)}(?:anonimowo(?!\\p{L})|${HIDDEN})`,
  `(?:osob\\p{L}+|źród\\p{L}+|urzędni\\p{L}+|przedstawiciel\\p{L}*)\\s+(?:zbliżon|zaznajomion|zorientowan|poinformowan|znając)\\p{L}*`,
  `(?:na\\s+warunk\\p{L}+\\s+|prosi\\p{L}*\\s+o\\s+|zachowa\\p{L}+\\s+|zastrzeg\\p{L}+\\s+(?:sobie\\s+)?)anonimowoś\\p{L}*`,
  `według\\s+(?:dwóch|dwojga|trzech|trojga|kilku)\\s+(?:\\p{L}+\\s+)?źródeł`,
  `według\\s+jednego\\s+ze\\s+źródeł(?!\\p{L})(?:\\s+gazety(?!\\p{L}))?`,
  `nieoficjalnie\\s+(?:dowiedz|ustali|mówi|twierdz|poinformowa|przyzna)\\p{L}*`,
].map((pattern) => new RegExp(`(?<!\\p{L})${pattern}`, "iu"));

/** The wording that points at the unnamed informant ("anonimowych urzędników"), to be highlighted in a sentence. */
export const anonymousSourcePhrases = (sentence: string): string[] =>
  [...new Set(PATTERNS.flatMap((pattern) =>
    [...sentence.matchAll(new RegExp(pattern.source, "giu"))].map((match) => match[0])))];

export const anonymousSourceSentences = (text: string): string[] => {
  const sentences = text.split(/(?<=[.!?…])\s+|\n+/).map((sentence) => sentence.trim()).filter(Boolean);
  return [...new Set(sentences.filter((sentence) => PATTERNS.some((pattern) => pattern.test(sentence))))];
};
