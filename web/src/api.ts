// The page's calls: ask a question, fetch its run by ID until it has finished, and list the sources.
import type { Answer, Source } from "./types";

export type Outcome =
  | { status: "finished"; answer: Answer }
  | { status: "busy" | "failed"; message: string };

const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
// A run takes about a minute and rarely three; past ten, stop waiting rather than spin forever.
const GIVE_UP_MS = 10 * 60 * 1000;

export async function askQuestion(question: string, pollMs = 1500): Promise<Outcome> {
  const asked = await fetch("/api/questions", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question }),
  });
  if (asked.status === 503) return { status: "busy", message: (await asked.json()).message };
  if (!asked.ok) return { status: "failed", message: "The question could not be sent. Please try again." };
  const { id } = await asked.json();
  // No streaming yet: the API replies 202 until the run has finished.
  for (let waited = 0; waited < GIVE_UP_MS; waited += pollMs) {
    const response = await fetch(`/api/runs/${id}`);
    if (response.status !== 202) {
      const body = await response.json();
      if (body.status === "finished") return { status: "finished", answer: body.answer };
      return { status: "failed", message: body.message ?? "Something went wrong. Please try again later." };
    }
    await wait(pollMs);
  }
  return { status: "failed", message: "The answer is taking too long. Please try again later." };
}

export async function fetchSources(): Promise<Source[]> {
  const response = await fetch("/api/sources");
  if (!response.ok) throw new Error(`Sources request failed with ${response.status}`);
  return (await response.json()).sources;
}
