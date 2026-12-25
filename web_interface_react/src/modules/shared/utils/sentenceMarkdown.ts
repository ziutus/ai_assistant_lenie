// The NER view shows sentences of the stored text, which still carries Markdown: a list or a bold
// passage would otherwise read as one run-on line full of asterisks.

const BULLET = /(^|\n)[ \t]*[*+-][ \t]+/g;
const SOFT_BREAK = /(?<!\n)\n(?!\n|[ \t]*(?:[*+•-]|\d+\.)[ \t])/g;

/** Keep blank lines and list items on their own lines, join hard-wrapped lines, draw bullets. */
export const layoutSentence = (text: string): string => text.replace(SOFT_BREAK, " ").replace(BULLET, "$1• ");

export const startsWithBullet = (text: string): boolean => text.startsWith("• ");

export interface BoldPiece { text: string; bold: boolean }

/** Split on "**"; `bold` is the state carried over from the preceding text. */
export function splitBold(text: string, bold: boolean): { pieces: BoldPiece[]; bold: boolean } {
  const pieces: BoldPiece[] = [];
  text.split("**").forEach((part, index) => {
    if (index > 0) bold = !bold;
    if (part) pieces.push({ text: part, bold });
  });
  return { pieces, bold };
}

export const opensBold = (text: string): boolean => text.split("**").length % 2 === 0;
