import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { StrictMode } from "react";
import { App } from "./App";
import { AskBox } from "./home/AskBox";
import { Site } from "./Site";

function reply(status: number, body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }));
}

const answer = {
  run_id: "run-1",
  question: "q",
  kind: "answer",
  claims: [{ statement: "Stocks rose 5%.", citations: [] }],
  gap: null,
  message: null,
};

async function ask(question: string) {
  await userEvent.type(screen.getByLabelText(/your question/i), question);
  await userEvent.click(screen.getByRole("button", { name: /ask/i }));
}

afterEach(() => vi.unstubAllGlobals());

// The Research Assistant page asks for its worked example when it opens; these tests have none, and `fetch` sees only the question's calls.
function stubApi(fetch: (url: string, init?: RequestInit) => Promise<Response>, example?: unknown, notice: string | null = null) {
  vi.stubGlobal("fetch", (url: string, init?: RequestInit) =>
    url.startsWith("/api/forecasts/") ? reply(404, {}) :
    url === "/api/notice" ? reply(200, { message: notice }) :
    url === "/api/example" ? reply(example ? 200 : 404, example ?? { status: "not_found" }) : fetch(url, init));
}

const example = {
  id: "ask-example",
  run_id: "run-example",
  question: "How did US natural gas storage change in January 2026?",
  title: "How did US natural gas storage change in January 2026?",
  follow_up_to: null,
  kind: "answer",
  claims: [{
    statement: "Working gas in storage fell by 300 Bcf.",
    citations: [{ ref: "P1.1", quote: "fell by 300 Bcf", title: "Storage report", date: "2026-02-01",
                  url: "https://www.eia.gov/todayinenergy/detail.php?id=1", publisher: "EIA, Today in Energy" }],
  }],
  gap: null,
  message: null,
};

test("the Research Assistant page shows the question box, a worked example and how it works, with privacy in the footer", async () => {
  stubApi(vi.fn(), example);
  render(<Site path="/ask" />);
  expect(screen.getByLabelText(/your question/i)).toBeInTheDocument();
  // What is stored lives on the Privacy page, not under the question box.
  expect(screen.queryByText(/stored for 90 days/i)).not.toBeInTheDocument();
  // That a question may be listed publicly is said under the box, before it is asked.
  expect(screen.getByLabelText(/your question/i)).toHaveAccessibleDescription(
    "Your question and answer may appear in Shared Research. Leave out personal details.");
  expect(within(screen.getByRole("contentinfo")).getByRole("link", { name: "Privacy" })).toHaveAttribute("href", "/privacy");
  expect(screen.getByRole("heading", { name: /how it works/i })).toBeInTheDocument();
  expect(await screen.findByText(example.question)).toBeInTheDocument();
  expect(screen.getByText("Working gas in storage fell by 300 Bcf.")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Storage report" })).toHaveAttribute("href", example.claims[0].citations[0].url);
  expect(screen.getByRole("link", { name: /open this example/i })).toHaveAttribute("href", "/answers/ask-example");
});

test("with no example set, the Research Assistant page still explains itself", async () => {
  const fetch = vi.fn();
  stubApi(fetch);
  render(<App />);
  expect(screen.getByRole("heading", { name: /how it works/i })).toBeInTheDocument();
  // Let the example's 404 arrive before checking that nothing was shown for it.
  await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
  expect(screen.queryByText(/example/i)).not.toBeInTheDocument();
  expect(fetch).not.toHaveBeenCalled();
});

test("the page says what the assistant cannot read at present, and still takes questions", async () => {
  const notice = "EIA's reports are not available here at present.";
  stubApi(vi.fn(), undefined, notice);
  render(<App />);
  expect(await screen.findByText(notice)).toHaveAttribute("role", "status");
  expect(screen.getByLabelText(/your question/i)).toBeEnabled();
});

test("the example gives way to the visitor's own question", async () => {
  const stream = eventStream();
  stubApi(vi.fn().mockReturnValueOnce(reply(202, { id: "ask-1" })).mockReturnValueOnce(stream.response), example);
  render(<App />);
  expect(await screen.findByText(example.question)).toBeInTheDocument();
  await ask("How did US gas stocks change?");
  expect(screen.queryByText(example.question)).not.toBeInTheDocument();
  stream.send("end", { status: "failed", message: "Something went wrong." });
  stream.close();
  expect(await screen.findByRole("alert")).toBeInTheDocument();
});

// A stream the test feeds one server-sent event at a time, as the API sends them.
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
  return { response: Promise.resolve(new Response(body, { status: 200 })), send, push, close };
}

test("asks, shows each step while the run works, then the answer claim by claim", async () => {
  const stream = eventStream();
  const fetch = vi.fn().mockReturnValueOnce(reply(202, { id: "ask-1" })).mockReturnValueOnce(stream.response);
  stubApi(fetch);
  render(<App />);
  await ask("How did US gas stocks change?");
  stream.send("progress", { step: "start" });
  stream.send("progress", { step: "search", searches: [
    { publisher: "U.S. Energy Information Administration (EIA), Today in Energy", months: ["2026-01"] },
    { publisher: null, months: [] }] });
  expect(await screen.findByText(/Searching U\.S\. Energy Information Administration \(EIA\), Today in Energy for January 2026/)).toBeInTheDocument();
  expect(screen.getByText(/Searching all publishers/)).toBeInTheDocument();
  stream.push(": keep-alive\n\n");
  stream.send("progress", { step: "read" });
  stream.send("progress", { step: "check" });
  expect(await screen.findByText(/Checking the quotes/)).toBeInTheDocument();
  stream.send("answer", { ...answer, claims: [] });
  stream.send("claim", answer.claims[0]);
  expect(await screen.findByText("Stocks rose 5%.")).toBeInTheDocument();
  expect(screen.queryByText("Prices fell.")).not.toBeInTheDocument();
  stream.send("claim", { statement: "Prices fell.", citations: [] });
  expect(await screen.findByText("Prices fell.")).toBeInTheDocument();
  stream.send("end", { status: "finished", kind: "answer" });
  stream.close();
  await waitFor(() => expect(screen.getByRole("button", { name: /ask/i })).toHaveTextContent("Ask"));
  expect(screen.queryByText(/Checking the quotes/)).not.toBeInTheDocument();
  expect(fetch).toHaveBeenNthCalledWith(1, "/api/questions", expect.objectContaining({ method: "POST" }));
  expect(fetch).toHaveBeenLastCalledWith("/api/runs/ask-1/events", expect.anything());
});

test.each([
  ["answer", "The answer is ready."], ["refusal", "There is no answer this time. The page says why."],
  ["clarify", "The assistant asks for one more detail."],
])("a screen reader is told that the wait is over (%s), and the button keeps the keyboard's place", async (kind, words) => {
  const stream = eventStream();
  const fetch = vi.fn().mockReturnValueOnce(reply(202, { id: "ask-1" })).mockReturnValueOnce(stream.response);
  stubApi(fetch);
  const { container } = render(<App />);
  // On the page before its words, so that they are read out as a change.
  const status = container.querySelector(".read-out")!;
  expect(status).toHaveAttribute("aria-live", "polite");
  await userEvent.type(screen.getByLabelText(/your question/i), "How did US gas stocks change?");
  await userEvent.tab();
  await userEvent.keyboard("{Enter}");
  const button = screen.getByRole("button", { name: "Answering…" });
  expect(button).toHaveFocus();
  expect(button).toHaveAttribute("aria-disabled", "true");
  await userEvent.keyboard("{Enter}");
  expect(fetch.mock.calls.filter(([url]) => url === "/api/questions")).toHaveLength(1);
  stream.send("answer", { ...answer, kind, message: kind === "answer" ? null : "Which country?" });
  stream.send("end", { status: "finished", kind });
  stream.close();
  await waitFor(() => expect(status).toHaveTextContent(words));
  expect(container.querySelector(".read-out")).toBe(status);
  expect(screen.getByRole("button", { name: "Ask" })).toHaveFocus();
});

test("a refusal shows its outcome and no steps once the stream ends", async () => {
  const stream = eventStream();
  stubApi(vi.fn().mockReturnValueOnce(reply(202, { id: "ask-1" })).mockReturnValueOnce(stream.response));
  render(<App />);
  await ask("Winter 2027?");
  stream.send("answer", { ...answer, kind: "refusal", claims: [], message: "No answer.", gap: "No outlook." });
  stream.send("end", { status: "finished", kind: "refusal" });
  stream.close();
  expect(await screen.findByText("No verified answer in the archive")).toBeInTheDocument();
  expect(screen.getByText("No outlook.")).toBeInTheDocument();
  // Only a cited answer is shared.
  await waitFor(() => expect(screen.getByRole("button", { name: /ask/i })).toHaveTextContent("Ask"));
  expect(screen.queryByRole("button", { name: /copy link/i })).not.toBeInTheDocument();
});

test("a dropped stream is reopened and the finished answer read from it", async () => {
  const first = eventStream();
  const second = eventStream();
  stubApi(vi.fn()
    .mockReturnValueOnce(reply(202, { id: "ask-1" }))
    .mockReturnValueOnce(first.response)
    .mockReturnValueOnce(second.response));
  render(<App retryMs={1} />);
  await ask("How did US gas stocks change?");
  first.send("progress", { step: "start" });
  first.close();
  second.send("answer", { ...answer, claims: [] });
  second.send("claim", answer.claims[0]);
  second.send("end", { status: "finished", kind: "answer" });
  second.close();
  expect(await screen.findByText("Stocks rose 5%.")).toBeInTheDocument();
});

test("shows the busy reply when too many questions are running", async () => {
  stubApi(vi.fn().mockReturnValue(reply(503, { status: "busy", message: "Busy. Please try again shortly." })));
  render(<App />);
  await ask("Anything?");
  expect(await screen.findByRole("status")).toHaveTextContent("Busy. Please try again shortly.");
});

test("shows a plain message when the run failed", async () => {
  const stream = eventStream();
  stubApi(vi.fn().mockReturnValueOnce(reply(202, { id: "ask-1" })).mockReturnValueOnce(stream.response));
  render(<App />);
  stream.send("progress", { step: "start" });
  stream.send("end", { status: "failed", message: "Something went wrong." });
  stream.close();
  await ask("Anything?");
  expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong.");
});

test("a finished answer gets a copy-link control with its share link, not while it is still arriving", async () => {
  const stream = eventStream();
  stubApi(vi.fn().mockReturnValueOnce(reply(202, { id: "ask-1" })).mockReturnValueOnce(stream.response));
  const user = userEvent.setup();
  render(<App />);
  await user.type(screen.getByLabelText(/your question/i), "How did US gas stocks change?");
  await user.click(screen.getByRole("button", { name: /ask/i }));
  stream.send("answer", { ...answer, claims: [] });
  stream.send("claim", answer.claims[0]);
  expect(await screen.findByText("Stocks rose 5%.")).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /copy link/i })).not.toBeInTheDocument();
  stream.send("end", { status: "finished", kind: "answer" });
  stream.close();
  await user.click(await screen.findByRole("button", { name: /copy link/i }));
  expect(await navigator.clipboard.readText()).toBe(`${window.location.origin}/answers/ask-1`);
});

test("a failed run gets no copy-link control", async () => {
  const stream = eventStream();
  stubApi(vi.fn().mockReturnValueOnce(reply(202, { id: "ask-1" })).mockReturnValueOnce(stream.response));
  render(<App />);
  await ask("Anything?");
  stream.send("end", { status: "failed", message: "Something went wrong." });
  stream.close();
  expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong.");
  expect(screen.queryByRole("button", { name: /copy link/i })).not.toBeInTheDocument();
});

test("a finished answer or refusal can be flagged, a declined or out-of-scope question cannot", async () => {
  for (const [kind, flaggable] of [["answer", true], ["refusal", true], ["declined", false], ["out_of_scope", false]] as const) {
    const stream = eventStream();
    stubApi(vi.fn().mockReturnValueOnce(reply(202, { id: "ask-1" })).mockReturnValueOnce(stream.response));
    const { unmount } = render(<App />);
    await ask("How did US gas stocks change?");
    stream.send("answer", { ...answer, kind, claims: [], message: kind === "answer" ? null : "No answer." });
    expect(screen.queryByRole("button", { name: /not right/i })).not.toBeInTheDocument();
    stream.send("end", { status: "finished", kind });
    stream.close();
    await waitFor(() => expect(screen.getByRole("button", { name: /ask/i })).toHaveTextContent("Ask"));
    expect(!!screen.queryByRole("button", { name: /not right/i })).toBe(flaggable);
    unmount();
  }
});

test("a capped visitor gets the capped message and a link to the shared answers", async () => {
  const message = "You have used today's questions. You can still browse the answers others have shared.";
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(429, { status: "capped", message })));
  render(<App />);
  await ask("Anything?");
  expect(await screen.findByRole("status")).toHaveTextContent(message);
  expect(screen.getByRole("link", { name: /browse shared answers/i })).toHaveAttribute("href", "/answers");
});

test("an out-of-scope question shows the friendly message and no copy-link control", async () => {
  const stream = eventStream();
  stubApi(vi.fn().mockReturnValueOnce(reply(202, { id: "ask-1" })).mockReturnValueOnce(stream.response));
  render(<App />);
  await ask("Write me a poem");
  const message = "Sorry, that request is outside what this assistant does.";
  stream.send("answer", { ...answer, kind: "out_of_scope", claims: [], message });
  stream.send("end", { status: "finished", kind: "out_of_scope" });
  stream.close();
  expect(await screen.findByRole("heading", { name: /outside what this assistant does/i })).toBeInTheDocument();
  expect(screen.getByText(message)).toBeInTheDocument();
  await waitFor(() => expect(screen.getByRole("button", { name: /ask/i })).toHaveTextContent("Ask"));
  expect(screen.queryByRole("button", { name: /copy link/i })).not.toBeInTheDocument();
});

test("a question asked on Home is asked by the Research Assistant once, without being typed again", async () => {
  const sent: string[] = [];
  stubApi((url, init) => {
    if (url !== "/api/questions") return Promise.resolve(new Response("", { status: 404 }));
    sent.push(JSON.parse(String(init?.body)).question);
    return reply(503, { message: "Busy, try again shortly." });
  });
  const leave = vi.fn();
  const home = render(<AskBox leave={leave} />);
  await ask("How did US gas stocks change?");
  expect(leave).toHaveBeenCalledWith("/ask");
  home.unmount();

  const { unmount } = render(<StrictMode><Site path="/ask" /></StrictMode>);
  expect(await screen.findByText("Busy, try again shortly.")).toBeVisible();
  expect(screen.getByLabelText(/your question/i)).toHaveValue("How did US gas stocks change?");
  unmount();
  // Opening the page again does not spend another question.
  render(<Site path="/ask" />);
  expect(screen.getByLabelText(/your question/i)).toHaveValue("");
  expect(sent).toEqual(["How did US gas stocks change?"]);
});
