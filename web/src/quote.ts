// Where a cited quote sits in its passage, compared as the citation check compares them (`comparable` and `quoted` in
// scripts/rag_assistant/research_agent/utils/citations.py): whitespace collapsed, no space before closing punctuation
// or after an opening bracket, typographic quotes and dashes read as plain ones, and the PDF extractor's U+0002 read
// as a hyphen or, between letters, as nothing. So any quote that passed the check is found.

const PDF_HYPHEN = "\x02";
const TYPOGRAPHY: Record<string, string> = {
  "‘": "'", "’": "'", "‛": "'", "′": "'", "“": '"', "”": '"', "‟": '"', "″": '"',
  "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "−": "-",
};
const CLOSING = ",.;:!?%)]";
const OPENING = "([";
const LETTER = /\p{L}/u;
const WORD = /[\p{L}\p{N}_]/u;

/** The text as compared, with the index in the original text of each character it keeps. */
function comparable(text: string, joinSplitWords: boolean) {
  let chars = "";
  const at: number[] = [];
  for (let i = 0; i < text.length; i++) {
    let char = text[i];
    if (char === PDF_HYPHEN) {
      if (joinSplitWords && LETTER.test(text[i - 1] ?? "") && LETTER.test(text[i + 1] ?? "")) continue;
      char = "-";
    }
    for (const piece of char.normalize("NFKC")) {
      const plain = TYPOGRAPHY[piece] ?? piece;
      const last = chars.at(-1);
      if (/\s/.test(plain)) {
        if (last === undefined || last === " " || OPENING.includes(last)) continue;
        chars += " ";
      } else {
        if (CLOSING.includes(plain) && last === " ") {
          chars = chars.slice(0, -1);
          at.pop();
        }
        chars += plain;
      }
      at.push(i);
    }
  }
  return { chars, at };
}

/** The quote's [start, end) in the text, matched as whole words and numbers, or null when it is not there. */
export function findQuote(text: string, quote: string): [number, number] | null {
  const wanted = comparable(quote, false).chars.trim();
  if (!wanted) return null;
  for (const join of [false, true]) {
    const { chars, at } = comparable(text, join);
    for (let k = chars.indexOf(wanted); k >= 0; k = chars.indexOf(wanted, k + 1)) {
      const end = k + wanted.length;
      // "rose 5" must not light up part of "rose 50", as the check would not have accepted it there.
      const cutsWord = (WORD.test(wanted[0]) && WORD.test(chars[k - 1] ?? "")) ||
                       (WORD.test(wanted.at(-1)!) && WORD.test(chars[end] ?? ""));
      if (!cutsWord) return [at[k], at[end - 1] + 1];
    }
  }
  return null;
}
