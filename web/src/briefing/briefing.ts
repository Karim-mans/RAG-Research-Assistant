// Published briefings, read from the files the web server hands out beside the publications
// (scripts/briefing/published.py), so they open while the API is stopped. Until one is published the list is empty and
// no day has a file: a page then shows no briefing, and a briefing's address reads as a day that never had one. Turning
// publishing off leaves the published ones; trials are only ever on the dashboard (BriefingTrials.tsx).

const FILES = "/api/briefings/";

/** A quote as the briefing keeps it: the words, where they were read, and the document copy or figure behind them. */
export type Citation = {
  quote: string; title: string | null; date: string | null; url: string | null; locator: string | null;
  document: string | null; figure: string | null;
};
export type Claim = { statement: string; citations: Citation[] };
export type Sentence = { text: string; rests_on: string[] };
export type Item = {
  id: string; day: string | null; topics: string[]; region: string; sentences: Sentence[];
  claims: Record<string, Claim>; figures: Record<string, string>;
};
/** The snapshot a quote was read from, as the archive kept it when the briefing was published. */
export type DocumentCopy = { publisher: string; title: string | null; url: string; published_on: string | null };
export type Briefing = {
  format: "briefing/1"; date: string; cutoff: string; published_at: string; version: number;
  items: Item[]; documents: Record<string, DocumentCopy>;
};
export type Listed = { date: string; published_at: string; items: number; topics: string[] };

export const REGIONS: Record<string, string> = { us: "US", uk: "UK", global: "Global" };
/** A topic as a label shows it: "gas" as "Gas". */
export const topicName = (topic: string) => topic.charAt(0).toUpperCase() + topic.slice(1);

/** A briefing's own address, and the day an address names (or null). */
export const briefingPath = (day: string) => `/briefings/${day}`;
export function briefingDay(path: string): string | null {
  return path.match(/^\/briefings\/(\d{4}-\d\d-\d\d)\/?$/)?.[1] ?? null;
}

const isDay = (day: unknown) => typeof day === "string" && /^\d{4}-\d\d-\d\d$/.test(day);
const isItem = (item: Item) => Array.isArray(item?.sentences) && item.sentences.every(s => typeof s?.text === "string"
  && Array.isArray(s.rests_on)) && Array.isArray(item.topics) && typeof item.claims === "object" && item.claims !== null
  && typeof item.figures === "object" && item.figures !== null;

/** Whether a file is a briefing the page can draw: a broken one would take the whole page down. */
function isBriefing(file: Briefing): boolean {
  return file?.format === "briefing/1" && isDay(file.date) && Array.isArray(file.items) && file.items.every(isItem)
    && typeof file.documents === "object" && file.documents !== null;
}

/** The published briefings, newest first; none when there is no list or it cannot be read. */
export async function readList(): Promise<Listed[]> {
  const response = await fetch(FILES + "index.json");
  if (response.status === 404) return [];
  if (!response.ok) throw new Error(`The list of briefings could not be read: ${response.status}`);
  const file = await response.json();
  return Array.isArray(file?.briefings) ? file.briefings.filter((entry: Listed) => isDay(entry?.date)) : [];
}

/** A day's briefing, or null when that day has none. */
export async function readBriefing(day: string): Promise<Briefing | null> {
  if (!isDay(day)) return null;
  const response = await fetch(`${FILES}${day}.json`);
  if (response.status === 404) return null;
  if (!response.ok) throw new Error(`The briefing could not be read: ${response.status}`);
  const file = await response.json();
  if (!isBriefing(file)) throw new Error("The briefing's file is not in a form this page knows");
  return file;
}

/** One item's sources in the order its sentences name them: each quote once, and each checked figure once. */
export function sourcesOf(item: Item): { citations: Citation[]; figures: string[] } {
  const citations: Citation[] = [];
  const figures: string[] = [];
  const seen = new Set<string>();
  for (const named of item.sentences.flatMap(sentence => sentence.rests_on)) {
    const claim = item.claims[named];
    for (const citation of claim?.citations ?? []) {
      const key = `${citation.document ?? citation.figure}|${citation.quote}`;
      if (!seen.has(key)) { seen.add(key); citations.push(citation); }
      if (citation.figure && item.figures[citation.figure] && !figures.includes(citation.figure)) figures.push(citation.figure);
    }
    if (!claim && item.figures[named] && !figures.includes(named)) figures.push(named);
  }
  return { citations: citations.filter(citation => !citation.figure), figures };
}
