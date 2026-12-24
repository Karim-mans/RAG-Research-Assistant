// The ready-made data files (docs/forecast-files.md) are published one complete version at a time, and a small pointer
// names the current one. A page reads the pointer once and takes every file from that version, so it never mixes last
// night's data with tonight's. If its version has been removed since, the whole page starts again from the current one.
import { useEffect, useState, useSyncExternalStore } from "react";

const FILES = "/api/forecasts/";
// Beside the publications, so in none of them: how the last nightly run went for each section (SectionDate.tsx), other
// outlets' headlines (topic/Headlines.tsx) and the news meter (topic/NewsMeter.tsx).
const STATUS = "/api/status.json";
const HEADLINES = "/api/headlines.json";
const METER = "/api/news-attention.json";

/** Reads one data file by name. */
export type Load = (name: string) => Promise<unknown>;

/** Thrown when the publication holds no such file: an older bundle lacks some. */
export class NotPublished extends Error {}

type Publication = { load: Load; status: Load; headlines: Load; meter: Load; has: (name: string) => Promise<boolean> };

let current = publication();
const pages = new Set<() => void>();

/** Forget the version read before, as opening a page does. */
export function openPublication() {
  current = publication();
  pages.forEach(changed => changed());
}

// The files beside the publications are read again when the tab comes back into view, keeping the version: a page left
// open overnight then tells of the night's run and drops an outlet or a meter switched off since, and a file that could not be read
// is tried again. Not within a minute, so switching between tabs does not read them each time.
const FRESH_MS = 60 * 1000;
const lastRead: Record<string, { at: number; failed: boolean }> = {};
const isStale = (path: string) => path in lastRead && (lastRead[path].failed || Date.now() - lastRead[path].at > FRESH_MS);
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState !== "visible" || ![STATUS, HEADLINES, METER].some(isStale)) return;
  current = {
    ...current,
    status: isStale(STATUS) ? beside(STATUS) : current.status,
    headlines: isStale(HEADLINES) ? beside(HEADLINES) : current.headlines,
    meter: isStale(METER) ? beside(METER) : current.meter,
  };
  pages.forEach(changed => changed());
});

/** Reads one file beside the publications, once for the page, however many sections use it; once more after a failure. */
function beside(path: string): Load {
  let read: Promise<unknown> | undefined;
  return () => read ??= fetch(path).then(response => {
    if (!response.ok) throw new Error(`${path} could not be read: ${response.status}`);
    return response.json();
  }).then(
    content => { lastRead[path] = { at: Date.now(), failed: false }; return content; },
    error => { read = undefined; lastRead[path] = { at: Date.now(), failed: true }; throw error; },
  );
}

// A publication is deleted at once when a series is taken off the site. A page open on it starts again when the visitor
// comes back to it, or when it next needs a file, whichever is first; until then it keeps what it has drawn.
for (const event of ["focus", "visibilitychange"]) {
  window.addEventListener(event, () => {
    if (document.visibilityState === "visible") current.has("index.json").catch(() => {});
  });
}

/** The publication this page reads. Its `load` changes only when the page has to start again from another version. */
export function usePublication() {
  return useSyncExternalStore(changed => { pages.add(changed); return () => { pages.delete(changed); }; }, () => current);
}

/** The current version's name, or null when nothing is published. */
async function readPointer(): Promise<string | null> {
  const response = await fetch(FILES + "current.json");
  if (response.status === 404) return null;
  if (!response.ok) throw new Error(`The current version could not be read: ${response.status}`);
  const { version } = await response.json();
  if (typeof version !== "string") throw new Error("The pointer names no version");
  return version;
}

function publication(): Publication {
  let opened: Promise<string | null> | undefined;

  /** The file's response, or null if this version has no such file. */
  async function read(name: string, init?: RequestInit): Promise<Response | null> {
    // Read once for the page; a pointer that could not be read is asked for again with the next file.
    opened ??= readPointer().catch(error => { opened = undefined; throw error; });
    const version = await opened;
    if (version === null) return null;
    const path = `${FILES}${version}/${name}`;
    const response = await (init ? fetch(path, init) : fetch(path));
    if (response.status !== 404) return response;
    if (await readPointer() === version) return null;
    // The version is gone. Everything on the page is read again, so this answer is never waited for.
    if (current.load === self.load) openPublication();
    return new Promise(() => {});
  }

  const self: Publication = {
    async load(name) {
      const response = await read(name);
      if (!response) throw new NotPublished(name);
      if (!response.ok) throw new Error(`${name}: ${response.status}`);
      return response.json();
    },
    status: beside(STATUS),
    headlines: beside(HEADLINES),
    meter: beside(METER),
    async has(name) {
      const response = await read(name, { method: "HEAD" });
      if (response && !response.ok) throw new Error(`${name}: ${response.status}`);
      return response !== null;
    },
  };
  return self;
}

// After a failed look for a file, how long to wait before each further one.
const LOOK_AGAIN_MS = [1_000, 5_000, 30_000];

/** Whether the publication has a file, for the links to pages that need it; undefined until the first answer. Only the
 * server's word that there is no such file is a no: a look that fails says nothing about the file, so it counts as there
 * and is looked for again. */
export function useHas(name: string): boolean | undefined {
  const { has } = usePublication();
  const [found, setFound] = useState<boolean>();
  useEffect(() => {
    let wanted = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const look = (failures: number) => has(name).then(
      answer => { if (wanted) setFound(answer); },
      () => {
        if (!wanted) return;
        setFound(true);
        if (failures < LOOK_AGAIN_MS.length) timer = setTimeout(look, LOOK_AGAIN_MS[failures], failures + 1);
      },
    );
    look(0);
    return () => { wanted = false; clearTimeout(timer); };
  }, [has, name]);
  return found;
}

/** One data file: its data or its error, and neither while it loads. What was read with another `load` (so from
 * another version) is never returned. */
export function useFile<T>(load: Load, name: string | undefined): { data?: T; error?: unknown } {
  type Result = { data?: T; error?: unknown };
  const [read, setRead] = useState<{ load: Load; name: string; result: Result } | null>(null);
  useEffect(() => {
    if (!name) return;
    let wanted = true;
    const keep = (result: Result) => { if (wanted) setRead({ load, name, result }); };
    load(name).then(data => keep({ data: data as T }), error => keep({ error }));
    return () => { wanted = false; };
  }, [load, name]);
  return read?.load === load && read.name === name ? read.result : {};
}

/** One dated list of the publication, if it has the file in the format the page knows. */
export function useFeed<T extends object>(name: string, format: string, list: keyof T, date: keyof T): { data: T } | "loading" | "missing" | "failed" {
  const { data, error } = useFile<T & { format?: string }>(usePublication().load, name);
  if (error) return error instanceof NotPublished ? "missing" : "failed";
  if (data === undefined) return "loading";
  const entries = data?.[list];
  return data?.format === format && Array.isArray(entries) && entries.every(each => each && typeof each === "object")
    && typeof data[date] === "string" ? { data } : "failed";
}
