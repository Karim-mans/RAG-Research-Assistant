import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "./App";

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

test("asks, waits while the run is not finished, then shows the answer", async () => {
  const fetch = vi.fn()
    .mockReturnValueOnce(reply(202, { id: "ask-1" }))
    .mockReturnValueOnce(reply(202, { id: "ask-1", status: "running" }))
    .mockReturnValueOnce(reply(200, { id: "ask-1", status: "finished", answer }));
  vi.stubGlobal("fetch", fetch);
  render(<App pollMs={1} />);
  await ask("How did US gas stocks change?");
  expect(await screen.findByText("Stocks rose 5%.")).toBeInTheDocument();
  expect(fetch).toHaveBeenNthCalledWith(1, "/api/questions", expect.objectContaining({ method: "POST" }));
  expect(fetch).toHaveBeenLastCalledWith("/api/runs/ask-1");
});

test("shows the busy reply when too many questions are running", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(503, { status: "busy", message: "Busy. Please try again shortly." })));
  render(<App pollMs={1} />);
  await ask("Anything?");
  expect(await screen.findByRole("status")).toHaveTextContent("Busy. Please try again shortly.");
});

test("shows a plain message when the run failed", async () => {
  vi.stubGlobal("fetch", vi.fn()
    .mockReturnValueOnce(reply(202, { id: "ask-1" }))
    .mockReturnValueOnce(reply(200, { id: "ask-1", status: "failed", message: "Something went wrong." })));
  render(<App pollMs={1} />);
  await ask("Anything?");
  expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong.");
});
