// The page's calls: ask a question, follow its run's stream of events until it ends, give feedback and follow it the same way,
// read a shared answer or the worked example, open a cited passage, list the shared answers, list the sources, and read the dashboard.
import type { CitedPassage, Dashboard, FeedbackEvent, RunEvent, SharedAnswer, SharedListEntry, SourcesResponse, TrialMark } from "./types";

// Capped: the visitor has used today's questions (the API's capped reply), but can still browse shared answers.
export type Asked = { status: "asked"; id: string } | { status: "busy" | "capped" | "failed"; message: string };

// A run takes about a minute and rarely three; past ten, stop waiting rather than follow it forever.
const GIVE_UP_MS = 10 * 60 * 1000;
// A dropped stream is reopened this many times, waiting a little longer each time. The API replays a working run's steps from its "start" step,
// or a finished run's answer, so the page starts again from either.
const RECONNECTS = 3;

/** Thrown when the web server answers for the API, stopped for the nightly update; its message says about when it is back. */
export class Paused extends Error {}

/** Thrown when a saved answer exists but is not shown at present, as while a data series is off the site; its message says so. */
export class NotShown extends Error {}

/** fetch, telling the nightly update apart from a failure (deploy/Caddyfile sends its reply). */
async function request(path: string, init?: RequestInit): Promise<Response> {
  const response = await (init ? fetch(path, init) : fetch(path));
  if (response.status === 503) {
    const body = await response.clone().json().catch(() => null);
    if (body?.status === "paused") throw new Paused(body.message);
  }
  return response;
}

export async function askQuestion(question: string): Promise<Asked> {
  const asked = await request("/api/questions", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question }),
  });
  if (asked.status === 503) return { status: "busy", message: (await asked.json()).message };
  if (asked.status === 429) return { status: "capped", message: (await asked.json()).message };
  if (asked.status === 413) return { status: "failed", message: (await asked.json()).message };  // the web server's (deploy/Caddyfile)
  if (!asked.ok) return { status: "failed", message: "The question could not be sent. Please try again." };
  return { status: "asked", id: (await asked.json()).id };
}

/** Continue a question that ended with a clarifying question: with the visitor's reply, or without it (null). The
 * same question then runs again under the same ID, followed like a new one. */
export async function continueAsk(askId: string, reply: string | null): Promise<Asked> {
  const path = `/api/runs/${encodeURIComponent(askId)}/${reply === null ? "skip" : "reply"}`;
  const sent = await request(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    ...(reply === null ? {} : { body: JSON.stringify({ reply }) }),
  });
  const body = await sent.json().catch(() => ({}));
  if (sent.status === 503) return { status: "busy", message: body.message };
  if (sent.status === 429) return { status: "capped", message: body.message };
  if (sent.status !== 202) return { status: "failed", message: body.message ?? "The reply could not be sent. Please try again." };
  return { status: "asked", id: body.id };
}

export type Sent = { status: "sent"; id: string } | { status: "refused"; message: string };

/** Send a thumbs-down with its reason; the API answers with an ID to follow, or why it was not taken. */
export async function sendFeedback(askId: string, reason: string): Promise<Sent> {
  const sent = await request(`/api/runs/${encodeURIComponent(askId)}/feedback`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ reason }),
  });
  const body = await sent.json().catch(() => ({}));
  if (sent.status !== 202) return { status: "refused", message: body.message ?? "The feedback could not be sent. Please try again." };
  return { status: "sent", id: body.id };
}

/** Call `onEvent` for each event of the run until its end event; false if the stream never reached it. Throws Paused
 * when the nightly update has stopped the API. */
export function followRun(id: string, onEvent: (event: RunEvent) => void, retryMs = 2000): Promise<boolean> {
  return follow<RunEvent>(`/api/runs/${id}/events`, onEvent, retryMs);
}

/** The same for a piece of feedback: the investigation, any retry, then its end event. */
export function followFeedback(id: string, onEvent: (event: FeedbackEvent) => void, retryMs = 2000): Promise<boolean> {
  return follow<FeedbackEvent>(`/api/feedback/${id}/events`, onEvent, retryMs);
}

async function follow<E extends { event: string }>(path: string, onEvent: (event: E) => void, retryMs: number): Promise<boolean> {
  const signal = AbortSignal.timeout(GIVE_UP_MS);
  for (let attempt = 0; attempt <= RECONNECTS && !signal.aborted; attempt++) {
    if (attempt > 0) await wait(retryMs * attempt);
    try {
      const response = await request(path, { signal });
      if (!response.ok || !response.body) return false;
      for await (const event of readEvents<E>(response.body)) {
        onEvent(event);
        if (event.event === "end") return true;
      }
    } catch (error) {
      if (error instanceof Paused) throw error;
      // A network drop: try again.
    }
  }
  return false;
}

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

// Server-sent events, parsed by hand: EventSource reconnects on its own and cannot be told the stream has ended.
async function* readEvents<E>(body: ReadableStream<Uint8Array>): AsyncGenerator<E> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) return;
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n?/g, "\n");
    let end;
    while ((end = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      const fields = Object.fromEntries(
        block.split("\n").filter((line) => line.includes(":") && !line.startsWith(":")).map((line) => {
          const colon = line.indexOf(":");
          return [line.slice(0, colon), line.slice(colon + 1).replace(/^ /, "")];
        }),
      );
      if (fields.event && fields.data) yield { event: fields.event, data: JSON.parse(fields.data) } as E;
    }
  }
}

/** A finished answer by its ID, or null if none has it (unknown, still running or failed). */
export const fetchSharedAnswer = (id: string) => readShared(`/api/answers/${encodeURIComponent(id)}`);

/** The Research Assistant page's worked example, a shared answer chosen on the server; null if none is set. */
export const fetchExample = () => readShared("/api/example");

async function readShared(path: string): Promise<SharedAnswer | null> {
  const response = await request(path);
  if (response.status === 404) {
    const body = await response.json().catch(() => null);
    if (body?.status === "not_shown") throw new NotShown(body.message);
    return null;
  }
  if (!response.ok) throw new Error(`Shared answer request failed with ${response.status}`);
  return response.json();
}

/** A passage the answer `askId` cited by `ref`, or null if it cannot be shown (not cited, refused by the screen, or gone). */
export async function fetchCitation(askId: string, ref: string): Promise<CitedPassage | null> {
  const response = await request(`/api/runs/${encodeURIComponent(askId)}/citations/${encodeURIComponent(ref)}`);
  if (response.status === 404) return null;
  if (!response.ok) throw new Error(`Citation request failed with ${response.status}`);
  return response.json();
}

export async function fetchSharedAnswers(): Promise<SharedListEntry[]> {
  const response = await request("/api/answers");
  if (!response.ok) throw new Error(`Shared answers request failed with ${response.status}`);
  return (await response.json()).answers;
}

/** What the Research Assistant cannot read at present, or null. */
export async function fetchNotice(): Promise<string | null> {
  const response = await request("/api/notice");
  return response.ok ? (await response.json()).message : null;
}

/** Whether the site can investigate a forecast change; a message says why when they are paused. */
export async function fetchInvestigations(): Promise<{ available: boolean; message?: string }> {
  const response = await request("/api/investigations");
  if (!response.ok) throw new Error(`Investigations request failed with ${response.status}`);
  return response.json();
}

export async function fetchSources(): Promise<SourcesResponse> {
  const response = await request("/api/sources");
  if (!response.ok) throw new Error(`Sources request failed with ${response.status}`);
  return response.json();
}

/** Thrown while the dashboard is locked after too many wrong passwords; its message is the API's. */
export class DashboardLocked extends Error {}

/** The dashboard's figures, or null if the password is refused. The password goes in a header, never in the URL. */
export async function fetchDashboard(password: string): Promise<Dashboard | null> {
  const response = await request("/api/dashboard", { headers: { "X-Dashboard-Password": password } });
  if (response.status === 401) return null;
  if (response.status === 429) throw new DashboardLocked((await response.json()).message);
  if (!response.ok) throw new Error(`Dashboard request failed with ${response.status}`);
  return response.json();
}

/** Karim's mark on a night's trial, kept in the private briefing store; the API's message when it is refused. */
export async function markTrial(password: string, night: string, good: boolean, reason: string): Promise<TrialMark> {
  const response = await request(`/api/dashboard/briefings/${encodeURIComponent(night)}/mark`, {
    method: "POST", headers: { "X-Dashboard-Password": password, "Content-Type": "application/json" },
    body: JSON.stringify({ good, reason }),
  });
  const body = await response.json().catch(() => null);
  if (!response.ok) throw new Error(body?.message ?? `Saving the mark failed with ${response.status}`);
  return body.mark;
}

/** The feedback with its saved runs, as the export file's text. */
export async function exportFeedback(password: string): Promise<Blob> {
  const response = await request("/api/dashboard/feedback/export", { headers: { "X-Dashboard-Password": password } });
  if (!response.ok) throw new Error(`Feedback export failed with ${response.status}`);
  return response.blob();
}
