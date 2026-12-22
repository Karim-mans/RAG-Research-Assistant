// Published briefings, read from the files the web server hands out beside the publications
// (scripts/briefing/published.py), so they open while the API is stopped. Until one is published the list is empty and
// no day has a file: a page then shows no briefing, and a briefing's address reads as a day that never had one. Turning
// publishing off leaves the published ones; trials are only ever on the dashboard (BriefingTrials.tsx). A correction makes
// a new version and keeps the earlier ones at DAY.vN.json; a withdrawn briefing keeps its address and shows only the
// notice (scripts/briefing/corrections.py).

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
  /** Set, with no sentences or sources, while the item rests on data switched off on this site. */
  withheld?: string;
};
/** One change of a published briefing: what was done, when, and Karim's note or reason. */
export type Change = { version: number; at: string; change: "corrected" | "withdrawn" | "restored"; note?: string;
  reason?: string; from_version?: number };
/** The snapshot a quote was read from, as the archive kept it when the briefing was published. */
export type DocumentCopy = {
  publisher: string; title: string | null; url: string; published_on: string | null;
  /** Only a news outlet's document: its own report, its account of others' (relayed) or a roundup of them, who it credits, and what its licence asks to be shown. */
  reporting?: "original" | "relayed" | "roundup"; credits?: string[]; byline?: string | null; licence?: string; licence_url?: string;
};
export type Briefing = {
  format: "briefing/1"; date: string; cutoff: string; published_at: string; version: number;
  items: Item[]; documents: Record<string, DocumentCopy>; history: Change[];
  withdrawn?: { reason: string; at: string };
};
export type Listed = {
  date: string; published_at: string; items: number; topics: string[]; version: number; corrected: boolean;
  withdrawn: boolean;
};

export const REGIONS: Record<string, string> = { us: "US", uk: "UK", global: "Global" };
/** A topic as a label shows it: "gas" as "Gas". */
export const topicName = (topic: string) => topic.charAt(0).toUpperCase() + topic.slice(1);

/** A briefing's own address (an earlier version's with its number), and the day and version an address names. */
export const briefingPath = (day: string, version?: number) => `/briefings/${day}${version ? `/v${version}` : ""}`;
export function briefingAddress(path: string): { day: string; version?: number } | null {
  const found = path.match(/^\/briefings\/(\d{4}-\d\d-\d\d)(?:\/v([1-9]\d*))?\/?$/);
  return found ? { day: found[1], ...(found[2] && { version: Number(found[2]) }) } : null;
}

const isDay = (day: unknown) => typeof day === "string" && /^\d{4}-\d\d-\d\d$/.test(day);
const isItem = (item: Item) => (item?.withheld === undefined || typeof item.withheld === "string") && Array.isArray(item?.sentences) && item.sentences.every(s => typeof s?.text === "string"
  && Array.isArray(s.rests_on)) && Array.isArray(item.topics) && typeof item.claims === "object" && item.claims !== null
  && typeof item.figures === "object" && item.figures !== null;

/** Whether a file is a briefing the page can draw: a broken one would take the whole page down. */
function isBriefing(file: Briefing): boolean {
  return file?.format === "briefing/1" && isDay(file.date) && Array.isArray(file.items) && file.items.every(isItem)
    && typeof file.documents === "object" && file.documents !== null && Number.isInteger(file.version)
    && Array.isArray(file.history) && (file.withdrawn === undefined || typeof file.withdrawn?.reason === "string");
}

/** The published briefings, newest first; none when there is no list or it cannot be read. */
export async function readList(): Promise<Listed[]> {
  const response = await fetch(FILES + "index.json");
  if (response.status === 404) return [];
  if (!response.ok) throw new Error(`The list of briefings could not be read: ${response.status}`);
  const file = await response.json();
  return Array.isArray(file?.briefings) ? file.briefings.filter((entry: Listed) => isDay(entry?.date)) : [];
}

/** A day's briefing, or one of its earlier versions; null when that day (or that version) has none. */
export async function readBriefing(day: string, version?: number): Promise<Briefing | null> {
  if (!isDay(day) || (version !== undefined && !(Number.isInteger(version) && version > 0))) return null;
  const response = await fetch(`${FILES}${day}${version ? `.v${version}` : ""}.json`);
  if (response.status === 404) return null;
  if (!response.ok) throw new Error(`The briefing could not be read: ${response.status}`);
  const file = await response.json();
  if (!isBriefing(file)) throw new Error("The briefing's file is not in a form this page knows");
  return file;
}

/** The items a page shows from a briefing: none from a withdrawn one. One resting on a switched-off series stays, as
 * its notice. */
export function shownItems(briefing: Briefing, topic?: string): Item[] {
  if (briefing.withdrawn) return [];
  return briefing.items.filter(item => !topic || item.topics.includes(topic));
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
