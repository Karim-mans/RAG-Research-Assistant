import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "./App";
import { SharedAnswerPage } from "./SharedAnswerPage";
import { SourcesPage } from "./SourcesPage";

// Every page that shows an answer, and the Sources page, says the answers are not financial advice.

function reply(status: number, body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }));
}

const answer = {
  run_id: "run-1",
  question: "How did US gas stocks change?",
  kind: "answer",
  claims: [{ statement: "Stocks rose 5%.", citations: [] }],
  gap: null,
  message: null,
};

function expectAdviceLine() {
  expect(within(screen.getByRole("contentinfo")).getByText(/not financial advice/i)).toBeInTheDocument();
}

afterEach(() => vi.unstubAllGlobals());

test("a fresh answer carries the not-financial-advice line", async () => {
  const events = `event: answer\ndata: ${JSON.stringify(answer)}\n\nevent: end\ndata: {"status":"finished","kind":"answer"}\n\n`;
  const ask = vi.fn()
    .mockReturnValueOnce(reply(202, { id: "ask-1" }))
    .mockReturnValueOnce(Promise.resolve(new Response(events, { status: 200 })));
  // The first page also asks for its worked example; this test has none.
  vi.stubGlobal("fetch", (url: string, init?: RequestInit) =>
    url === "/api/example" ? reply(404, { status: "not_found" }) : ask(url, init));
  render(<App />);
  await userEvent.type(screen.getByLabelText(/your question/i), answer.question);
  await userEvent.click(screen.getByRole("button", { name: /ask/i }));
  expect(await screen.findByText("Stocks rose 5%.")).toBeInTheDocument();
  expectAdviceLine();
});

test("a shared answer opened from its link carries the not-financial-advice line", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, { ...answer, id: "ask-1" })));
  render(<SharedAnswerPage id="ask-1" />);
  expect(await screen.findByText("Stocks rose 5%.")).toBeInTheDocument();
  expectAdviceLine();
});

test("the Sources page carries the not-financial-advice line", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, { sources: [] })));
  render(<SourcesPage />);
  expectAdviceLine();
});
