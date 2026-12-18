// Where a cited quote sits in its passage, compared as the citation check compares them (`comparable`, `holds` and
// `quoted` in scripts/rag_assistant/research_agent/utils/citations.py): whitespace collapsed, no space before closing
// punctuation or after an opening bracket, typographic quotes and dashes read as plain ones, the PDF extractor's U+0002
// read as a hyphen or, between letters, as nothing, the sentence punctuation a model adds at a quote's end left out, and
// whole words and numbers only. The page markers of a reading around a PDF passage, a space beside a dash and, outside a
// table row, the case of a quote's first letter are read past too. A table quote that skips cells of a row
// (`in_one_row`) is matched by `quotedRow`.

const PDF_HYPHEN = "\x02";
const TYPOGRAPHY: Record<string, string> = {
  "‘": "'", "’": "'", "‛": "'", "′": "'", "“": '"', "”": '"', "‟": '"', "″": '"',
  "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "−": "-",
};
const CLOSING = ",.;:!?%)]";
const OPENING = "([";
const LETTER = /\p{L}/u;
const WORD = /[\p{L}\p{N}_]/u;
// A number's decimal or thousands mark before a quote, or after it a number's or an abbreviation's continuation.
const NUMBER_BEFORE = /\p{Nd}[.,]$/u;
const NUMBER_OR_ABBREVIATION_AFTER = /^(?:[.,]\p{Nd}|\.[\p{L}\p{N}_])/u;

// The page a reading around a PDF passage puts before each printed line ("PDF p. 6 · ").
const PAGE_MARKER = /^PDF p\. \d+ · /gm;
// A space beside a dash, except one before a minus sign ("3.0 -1.2", "4 -$2.5 billion").
const DASH_SPACE = / ?- | -(?!(?:US\$|[$£€¥])?\.?\p{Nd})/gu;
const NEGATIVE = /^-(?:US\$|[$£€¥])?\.?\p{Nd}/u;
// What may be a quoted table row, whose label keeps its case: cells, a dotted leader, two figures at its end, or at most
// 12 words with a figure last.
const TWO_FIGURES_LAST = /(?: -?(?:US\$|[$£€¥])?\p{Nd}+(?:,\p{Nd}{3})*(?:\.\p{Nd}+)?%?){2,}$/u;
const SHORT_FIGURE_LAST = /^(?:\S+ ){0,11}\S*\p{Nd}\S*$/u;
const isRow = (quote: string) => /\||\.{3}/.test(quote) || TWO_FIGURES_LAST.test(quote) || SHORT_FIGURE_LAST.test(quote);

/** The text as compared, with the index in the original text of each character it keeps. */
function comparable(text: string, joinSplitWords: boolean, dropPageMarkers = false) {
  let chars = "";
  const at: number[] = [];
  const markers = new Map(dropPageMarkers ? [...text.matchAll(PAGE_MARKER)].map((m) => [m.index, m[0].length]) : []);
  for (let i = 0; i < text.length; i++) {
    const marker = markers.get(i);
    if (marker) {
      i += marker - 1;
      continue;
    }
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

/** Compared text without the spaces beside its dashes. */
function closeDashes({ chars, at }: { chars: string; at: number[] }) {
  const dropped = new Set<number>();
  for (const match of chars.matchAll(DASH_SPACE)) {
    for (let k = 0; k < match[0].length; k++) if (match[0][k] === " ") dropped.add(match.index + k);
  }
  return { chars: chars.split("").filter((_, k) => !dropped.has(k)).join(""), at: at.filter((_, k) => !dropped.has(k)) };
}

/** The quote's [start, end) in the text, matched as whole words and numbers, or null when it is not there. */
export function findQuote(text: string, quote: string): [number, number] | null {
  // As `compared_quote`: a model ends a quote with a full stop where the passage's sentence goes on.
  const wanted = comparable(quote, false).chars.replace(/[.;:! ]+$/, "").trim();
  if (!wanted) return null;
  const readings = [false, true].flatMap((drop) => [false, true].map((join) => comparable(text, join, drop)));
  for (const q of firstLetterCases(wanted)) {
    for (const reading of readings) {
      // As `holds`: "4 - 2.5" closed up must not be read as holding "-2.5".
      const closed = q.replace(DASH_SPACE, "-");
      const found = locate(reading, q) ?? (NEGATIVE.test(closed) ? null : locate(closeDashes(reading), closed));
      if (found) return found;
    }
  }
  return null;
}

function firstLetterCases(quote: string) {
  if (isRow(quote)) return [quote];
  const [first, rest] = [quote[0], quote.slice(1)];
  return [quote, (first === first.toLowerCase() ? first.toUpperCase() : first.toLowerCase()) + rest];
}

function locate({ chars, at }: { chars: string; at: number[] }, wanted: string): [number, number] | null {
  for (let k = chars.indexOf(wanted); k >= 0; k = chars.indexOf(wanted, k + 1)) {
    const end = k + wanted.length;
    if (!cutsWord(chars, k, end, wanted)) return [at[k], at[end - 1] + 1];
  }
  return null;
}

/** As `contains`: a quote starting or ending with a letter or digit may not continue a word or a number ("rose 2" in
 * "rose 2.5", "5%" in "0.5%"), nor end inside an abbreviation ("the U" in "the U.S."). */
function cutsWord(chars: string, start: number, end: number, quote: string) {
  const before = chars.slice(Math.max(0, start - 2), start);
  const after = chars.slice(end, end + 2);
  const startCuts = WORD.test(quote[0]) && (WORD.test(before.at(-1) ?? "") || NUMBER_BEFORE.test(before));
  const endCuts = WORD.test(quote.at(-1)!) && (WORD.test(after[0] ?? "") || NUMBER_OR_ABBREVIATION_AFTER.test(after));
  return startCuts || endCuts;
}

/** The index of the table row a quote cites, read as the citation check reads a table quote: anywhere in the row, or
 * (`in_one_row`) as cells of one row in order, each inside one of its cells, skipping cells between them. A quote
 * found in several rows (a label repeated in a later year) cites one of the cited passage's own rows. -1 when no row
 * holds it. */
export function quotedRow(rows: string[], quote: string, passage: string): number {
  const pieces = quote.split("|").map((piece) => piece.trim()).filter(Boolean);
  const holds = (row: string) => findQuote(row, quote) !== null || (pieces.length > 1 && inOneRow(row, pieces));
  const own = new Set(passage.split("\n"));
  const inPassage = rows.findIndex((row) => own.has(row) && holds(row));
  return inPassage >= 0 ? inPassage : rows.findIndex(holds);
}

/** A model quoting a wide row keeps the cells it needs and drops the rest; each kept cell must sit in one cell. */
function inOneRow(row: string, pieces: string[]) {
  const cells = row.split("|");
  let at = 0;
  for (const piece of pieces) {
    while (at < cells.length && findQuote(cells[at], piece) === null) at++;
    if (at === cells.length) return false;
    at++;
  }
  return true;
}
