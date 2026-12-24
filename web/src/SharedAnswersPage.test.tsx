import { render, screen, within } from "@testing-library/react";
import { SharedAnswersPage } from "./SharedAnswersPage";

function reply(status: number, body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }));
}

afterEach(() => vi.unstubAllGlobals());

test("lists the shared answers in the API's order, newest first, each opening its shared link", async () => {
  const fetch = vi.fn().mockReturnValue(reply(200, { answers: [
    { id: "ask-new", question: "Context. Did prices fall?", title: "Did prices fall?", follow_up_to: "Why did Brent change?", answered_at: "2026-12-14T10:00:00+00:00" },
    { id: "ask old", question: "How did US gas stocks change?", title: "How did US gas stocks change?", follow_up_to: null, answered_at: "2026-12-01T09:00:00+00:00" },
  ] }));
  vi.stubGlobal("fetch", fetch);
  render(<SharedAnswersPage />);
  const items = within(await screen.findByRole("list", { name: /shared answers/i })).getAllByRole("listitem");
  expect(items.map((item) => within(item).getByRole("link").textContent)).toEqual([
    "Did prices fall?", "How did US gas stocks change?"]);
  expect(within(items[1]).getByRole("link")).toHaveAttribute("href", "/answers/ask%20old");
  expect(items[0]).toHaveTextContent("14 December 2026");
  expect(items[0]).toHaveTextContent("A follow-up to “Why did Brent change?”");
  expect(items[1]).not.toHaveTextContent("follow-up");
  expect(fetch).toHaveBeenCalledWith("/api/answers");
});

test("says so when nothing has been shared yet", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, { answers: [] })));
  render(<SharedAnswersPage />);
  expect(await screen.findByText(/no answers have been shared yet/i)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "Ask the Research Assistant" })).toHaveAttribute("href", "/ask");
});

test("says when answers are left out, and not that none was shared", async () => {
  const message = "Answers that may rest on EIA's reports are not shown at present.";
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, { answers: [], message })));
  render(<SharedAnswersPage />);
  expect(await screen.findByRole("status")).toHaveTextContent(message);
  expect(screen.queryByText(/no answers have been shared yet/i)).toBeNull();
  expect(screen.getByRole("link", { name: "Ask the Research Assistant" })).toHaveAttribute("href", "/ask");
});

test("an unreachable API shows an error", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(500, {})));
  render(<SharedAnswersPage />);
  expect(await screen.findByRole("alert")).toHaveTextContent(/could not be loaded/i);
});
