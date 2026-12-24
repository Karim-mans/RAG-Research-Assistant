import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "./App";
import { SharedAnswerPage } from "./SharedAnswerPage";

function reply(status: number, body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }));
}

function eventStream() {
  let push!: (chunk: string) => void;
  let close!: () => void;
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      push = (chunk) => controller.enqueue(new TextEncoder().encode(chunk));
      close = () => controller.close();
    },
  });
  const send = (event: string, data: unknown) => push(`event: ${event}\ndata: ${JSON.stringify(data)}\n\n`);
  return { response: Promise.resolve(new Response(body, { status: 200 })), send, close };
}

const QUESTION = "Why are food prices still going up?";
const PLACE = "Which country or region do you mean? The archive covers mainly the US, the UK and Germany.";
const base = { run_id: "run-1", question: QUESTION, title: QUESTION, follow_up_to: null, gap: null, detail_kind: null, detail_reply: null };
const clarify = { ...base, kind: "clarify", claims: [], message: PLACE, detail_kind: "place" };
const answered = { ...base, kind: "answer", claims: [{ statement: "UK food inflation was 4%.", citations: [] }], message: null };

afterEach(() => vi.unstubAllGlobals());

// The question ends with its clarifying question; the test then queues what the reply or skip call returns.
type Fetch = (url: string, init?: RequestInit) => Promise<Response>;

async function askedForPlace(fetch: ReturnType<typeof vi.fn<Fetch>>) {
  const first = eventStream();
  fetch.mockReturnValueOnce(reply(202, { id: "ask-1" })).mockReturnValueOnce(first.response);
  vi.stubGlobal("fetch", (url: string, init?: RequestInit) =>
    url === "/api/notice" ? reply(200, { message: null }) :
    url === "/api/example" ? reply(404, { status: "not_found" }) : fetch(url, init));
  render(<App />);
  await userEvent.type(screen.getByLabelText(/your question/i), QUESTION);
  await userEvent.click(screen.getByRole("button", { name: /^ask$/i }));
  first.send("answer", clarify);
  first.send("end", { status: "finished", kind: "clarify" });
  first.close();
  return await screen.findByLabelText(PLACE);
}

test("the clarifying question shows with a reply box; the reply continues the same question to its answer", async () => {
  const fetch = vi.fn<Fetch>();
  const box = await askedForPlace(fetch);
  // The reply is shown with the shared answer, so the box says that before it is sent.
  expect(box).toHaveAccessibleDescription("Your reply may appear in Shared Research too. Leave out personal details.");
  // No share link or feedback for a question that has not been answered yet.
  expect(screen.queryByRole("button", { name: /copy link/i })).not.toBeInTheDocument();
  expect(screen.getByRole("button", { name: /answer without it/i })).toBeInTheDocument();
  const second = eventStream();
  fetch.mockReturnValueOnce(reply(202, { id: "ask-1" })).mockReturnValueOnce(second.response);
  await userEvent.type(box, "UK");
  await userEvent.click(screen.getByRole("button", { name: /send/i }));
  expect(fetch).toHaveBeenCalledWith("/api/runs/ask-1/reply", expect.objectContaining({ method: "POST", body: JSON.stringify({ reply: "UK" }) }));
  second.send("progress", { step: "start" });
  second.send("progress", { step: "read" });
  // The box gives way to the progress steps.
  await waitFor(() => expect(screen.queryByLabelText(PLACE)).not.toBeInTheDocument());
  second.send("answer", { ...answered, claims: [], detail_reply: "UK" });
  second.send("claim", answered.claims[0]);
  second.send("end", { status: "finished", kind: "answer" });
  second.close();
  expect(await screen.findByText("UK food inflation was 4%.")).toBeInTheDocument();
  // The question and the reply both stay above the answer.
  expect(screen.getByLabelText(/your question/i)).toHaveValue(QUESTION);
  expect(screen.getByText("Asked about: UK")).toBeInTheDocument();
  expect(await screen.findByRole("button", { name: /copy link/i })).toBeInTheDocument();
});

test("answer without it answers the question as asked", async () => {
  const fetch = vi.fn<Fetch>();
  await askedForPlace(fetch);
  const second = eventStream();
  fetch.mockReturnValueOnce(reply(202, { id: "ask-1" })).mockReturnValueOnce(second.response);
  await userEvent.click(screen.getByRole("button", { name: /answer without it/i }));
  expect(fetch).toHaveBeenCalledWith("/api/runs/ask-1/skip", expect.objectContaining({ method: "POST" }));
  second.send("answer", answered);
  second.send("end", { status: "finished", kind: "answer" });
  second.close();
  expect(await screen.findByText("UK food inflation was 4%.")).toBeInTheDocument();
  expect(screen.queryByText(/asked about/i)).not.toBeInTheDocument();
});

test("a refused reply shows why and keeps the box", async () => {
  const fetch = vi.fn<Fetch>();
  const box = await askedForPlace(fetch);
  fetch.mockReturnValueOnce(reply(429, { status: "capped", message: "Today's spending limit." }));
  await userEvent.type(box, "UK");
  await userEvent.click(screen.getByRole("button", { name: /send/i }));
  expect(await screen.findByText(/Today's spending limit\./)).toBeInTheDocument();
  expect(screen.getByLabelText(PLACE)).toBeInTheDocument();
});

test("a shared clarified answer shows the question, then what it asked about, then the answer", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, { ...answered, id: "ask-1", detail_reply: "UK" })));
  render(<SharedAnswerPage id="ask-1" />);
  const heading = await screen.findByRole("heading", { name: QUESTION });
  const asked = screen.getByText("Asked about: UK");
  const claim = screen.getByText("UK food inflation was 4%.");
  expect(heading.compareDocumentPosition(asked) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  expect(asked.compareDocumentPosition(claim) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
});
