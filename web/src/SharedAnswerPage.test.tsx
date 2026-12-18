import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { sharePath, sharedAnswerId } from "./ShareLink";
import { SharedAnswerPage } from "./SharedAnswerPage";

function reply(status: number, body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }));
}

const shared = {
  id: "ask-1",
  run_id: "run-cited",
  question: "How did US gas stocks change?",
  kind: "answer",
  claims: [{
    statement: "Stocks rose 5%.",
    citations: [{ ref: "P1.1", quote: "rose 5 percent", title: "Storage report", date: "2026-02-01",
                  url: "https://www.eia.gov/todayinenergy/detail.php?id=1", publisher: "EIA, Today in Energy" }],
  }],
  gap: "No figure for March.",
  message: null,
};

afterEach(() => vi.unstubAllGlobals());

test("shows the shared question and its answer with citations, read by its ID", async () => {
  const fetch = vi.fn().mockReturnValue(reply(200, shared));
  vi.stubGlobal("fetch", fetch);
  render(<SharedAnswerPage id="ask-1" />);
  expect(await screen.findByRole("heading", { name: "How did US gas stocks change?" })).toBeInTheDocument();
  expect(screen.getByText("Stocks rose 5%.")).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Storage report" })).toHaveAttribute("href", shared.claims[0].citations[0].url);
  expect(screen.getByText("No figure for March.")).toBeInTheDocument();
  expect(fetch).toHaveBeenCalledWith("/api/answers/ask-1");
  // Only a read: no question is asked and no stream is opened.
  expect(fetch).toHaveBeenCalledTimes(1);
});

test("an unknown, unfinished or unshared ID shows a not-found page", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(404, { status: "not_found", message: "No shared answer has this ID." })));
  render(<SharedAnswerPage id="nope" />);
  expect(await screen.findByRole("heading", { name: /answer not found/i })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: /ask your own question/i })).toHaveAttribute("href", "/ask");
});

test("an unreachable API shows an error rather than not found", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(500, {})));
  render(<SharedAnswerPage id="ask-1" />);
  expect(await screen.findByRole("alert")).toHaveTextContent(/could not be loaded/i);
  expect(screen.queryByRole("heading", { name: /answer not found/i })).not.toBeInTheDocument();
});

test("the shared answer has a copy-link control that copies its own link", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, shared)));
  const user = userEvent.setup();
  render(<SharedAnswerPage id="ask-1" />);
  await user.click(await screen.findByRole("button", { name: /copy link/i }));
  expect(await navigator.clipboard.readText()).toBe(`${window.location.origin}/answers/ask-1`);
  expect(screen.getByRole("status")).toHaveTextContent(/link copied/i);
});

test("a share link's path reads back as its ID, and other paths as none", () => {
  expect(sharedAnswerId(sharePath("ask-1"))).toBe("ask-1");
  expect(sharedAnswerId("/answers/ask-1/")).toBe("ask-1");
  expect(sharedAnswerId("/sources")).toBeNull();
  expect(sharedAnswerId("/answers/")).toBeNull();
  expect(sharedAnswerId("/answers/%E0")).toBe("%E0");
});
