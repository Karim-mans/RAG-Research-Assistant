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
  title: "How did US gas stocks change?",
  follow_up_to: null,
  kind: "answer",
  claims: [{
    statement: "Stocks rose 5%.",
    citations: [{ ref: "P1.1", quote: "rose 5 percent", title: "Storage report", date: "2026-02-01",
                  url: "https://www.eia.gov/todayinenergy/detail.php?id=1", publisher: "EIA, Today in Energy" }],
  }],
  gap: "No figure for March.",
  message: null,
  answered_at: "2026-12-14T23:30:00+00:00",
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

test.each([null, "2026-11-10"])("says when it was answered, whether its question had a cutoff or not (%s)", async (cutoff) => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, { ...shared, cutoff })));
  render(<SharedAnswerPage id="ask-1" />);
  const line = await screen.findByText(/^Answered on/);
  expect(line).toHaveTextContent("Answered on 14 December 2026");
  expect(line.querySelector("time")).toHaveAttribute("dateTime", shared.answered_at);
  expect(screen.queryAllByText("Using documents up to 10 November 2026")).toHaveLength(cutoff ? 1 : 0);
});

const CHANGE = "Why did the January 2027 Henry Hub forecast change between the October and November 2026 outlooks?";
const figure = (edition: string, kind: string, target_period = "2027-01") => ({ series_id: "NGHHUUS", edition, kind, target_period,
  name: "Henry Hub natural gas spot price", unit: "dollars per million Btu", value: 4, file_name: "x.xlsx", sheet: "2tab",
  cell: "BK26", url: "https://www.eia.gov/x.xlsx" });
const THIS_CHANGE = { name: "See this change in the Forecast Explorer" };

test("a follow-up is titled by what was typed, names its change and leads back to it in the Explorer", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, { ...shared, question: "Context. Use only… Did storage matter?",
    title: "Did storage matter?", follow_up_to: CHANGE, figures: [figure("2026-10", "forecast"), figure("2026-11", "forecast")] })));
  render(<SharedAnswerPage id="ask-1" />);
  expect(await screen.findByRole("heading", { level: 1 })).toHaveTextContent(/^Did storage matter\?$/);
  expect(screen.getByText(new RegExp("follow-up to “" + CHANGE.replace("?", "\\?")))).toBeVisible();
  expect(screen.getByRole("link", THIS_CHANGE)).toHaveAttribute("href",
    "/forecasts?series=NGHHUUS&edition=2026-11&overlays=2026-10&from=2027&to=2027&point=2027-01");
});

test("an explained forecast error opens the forecast's edition with what happened revealed", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, { ...shared,
    figures: [figure("2026-01", "forecast", "2026-03"), figure("2026-11", "history", "2026-03")] })));
  render(<SharedAnswerPage id="ask-1" />);
  expect(await screen.findByRole("link", THIS_CHANGE)).toHaveAttribute("href",
    "/forecasts?series=NGHHUUS&edition=2026-01&from=2026&to=2026&point=2026-03&reveal=1&outcome=2026-11");
});

test("an ordinary answer has no link to the Explorer", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, shared)));
  render(<SharedAnswerPage id="ask-1" />);
  await screen.findByRole("article", { name: "Answer" });
  expect(screen.queryByRole("link", THIS_CHANGE)).toBeNull();
});

test("an unknown, unfinished or unshared ID shows a not-found page", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(404, { status: "not_found", message: "No shared answer has this ID." })));
  render(<SharedAnswerPage id="nope" />);
  expect(await screen.findByRole("heading", { name: /answer not found/i })).toBeInTheDocument();
  expect(screen.getByRole("link", { name: /ask your own question/i })).toHaveAttribute("href", "/ask");
});

test("an answer hidden while a data series is off says it is not shown at present, not that its link is wrong", async () => {
  const message = "This answer is not shown at present.";
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(404, { status: "not_shown", message })));
  render(<SharedAnswerPage id="ask-1" />);
  expect(await screen.findByText(message)).toHaveAttribute("role", "status");
  expect(screen.queryByRole("heading", { name: /answer not found/i })).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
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
