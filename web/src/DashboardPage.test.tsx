import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { DashboardPage } from "./DashboardPage";
import { Site } from "./Site";
import BRIEFING from "./briefing/fixtures/2026-04-01.json";

function reply(status: number, body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }));
}

const kinds = ["cited_answer", "evidence_gap", "refusal", "citation_failure", "out_of_scope", "capped", "error"];
const zero = Object.fromEntries(kinds.map((kind) => [kind, 0]));
const noSpend = { spend_usd: 0, questions_costed: 0, cost_per_question_usd: null, spend_by_model: {}, unpriced_calls: 0 };
const figures = {
  outcome_kinds: kinds,
  days: [
    { day: "2026-12-10", questions: 3, visitors: 2, returning_visitors: 0, outcomes: { ...zero, cited_answer: 2, refusal: 1 }, feedback: 0,
      spend_usd: 0.0123, questions_costed: 3, cost_per_question_usd: 0.0041,
      spend_by_model: { "gpt-6-luna": 0.0103, "rerank-v5.0-pro": 0.002 }, unpriced_calls: 0 },
    { day: "2026-12-11", questions: 2, visitors: 2, returning_visitors: 1, outcomes: { ...zero, evidence_gap: 1, error: 1 }, feedback: 0,
      ...noSpend },
  ],
  today: { day: "2026-12-11", spend_usd: 0.0062, questions_costed: 2, cost_per_question_usd: 0.0031,
           spend_by_model: { "gpt-6-luna": 0.0062 }, unpriced_calls: 1 },
  speed: { overall: { count: 5, median_seconds: 30, p95_seconds: 100 },
           steps: { model: { count: 5, median_seconds: 6, p95_seconds: 50 },
                    search: { count: 4, median_seconds: 6.5, p95_seconds: 9 } } },
  service: { throughput: { questions: 5, days: 2, per_day: 2.5, per_hour: 0.104,
                           busiest_hour: { hour: "2026-12-10T09", questions: 2 } },
             errors: { ran: 4, errors: 1, error_rate: 0.25 },
             uptime: { checks: 4, passed: 3, uptime: 0.75, last_check: "2026-12-11T12:00:00+00:00", last_ok: true } },
  routing: { ran: 6, escalated: 4, cited: 2,
             by_reason: { citation_repair: { escalated: 2, cited: 1 }, retry: { escalated: 2, cited: 1 } } },
  ingestion: {
    last: { version: "daily-20261214T030000Z", day: "2026-12-14", started_at: "2026-12-14T03:00:00+00:00",
            ended_at: "2026-12-14T03:04:10+00:00", status: "succeeded", step: null, reason: null, documents_added: 2,
            passages_embedded: 14, spend_usd: 0.0031,
            added: { eia_news: { documents: 2, checked: 5, files: 0 }, bls: { documents: 0, checked: 1, files: 0 } } },
    failures: [{ version: "daily-20261212T030000Z", day: "2026-12-12", started_at: "2026-12-12T03:00:00+00:00",
                 ended_at: "2026-12-12T03:01:00+00:00", status: "failed", step: "collect",
                 reason: "RuntimeError: Collecting bls failed: HTTPError: 503", documents_added: 0,
                 passages_embedded: null, spend_usd: null, added: {} }],
    measured_runs: [
      { version: "daily-20261214T030000Z", started_at: "2026-12-14T03:00:00+00:00", status: "succeeded",
        machine: { memory_bytes: 2e9, swap_bytes: 4.2e9 },
        steps: [
          { step: "backup", outcome: "ok", seconds: 4.23, peak_memory_bytes: 3e8, peak_swap_bytes: 0, least_free_bytes: 5.64e9,
            least_disk_bytes: 1.13e10 },
          { step: "public_index", outcome: "ok", seconds: 1200, peak_memory_bytes: 1.72e9, peak_swap_bytes: 3.4e9,
            least_free_bytes: 5.6e8, least_disk_bytes: 2.8e9 },
        ] },
      { version: "daily-20261213T030000Z", started_at: "2026-12-13T03:00:00+00:00", status: "interrupted",
        machine: { memory_bytes: 2e9, swap_bytes: 4.2e9 },
        steps: [
          { step: "backup", outcome: "ok", seconds: 5, peak_memory_bytes: 3.1e8, peak_swap_bytes: null, least_free_bytes: 5.5e9,
            unread: { peak_swap_bytes: "the kernel does not report the swap of a process" } },
          { step: "public_index", outcome: "interrupted" },
        ] },
    ],
  },
  spend_cap: { day: "2026-12-11", cap_usd: 2, spent_usd: 0.5, reached: false },
  mcp: {
    kinds: ["search", "publishers", "expansion"], outcome_kinds: ["served", "screened", "capped", "error"],
    days: [{ day: "2026-12-11", calls: 4, callers: 2, by_kind: { search: 3, publishers: 1, expansion: 0 },
             outcomes: { served: 2, screened: 1, capped: 0, error: 1 }, refusals: 1, spend_usd: 0.0042 }],
  },
  feedback: [],
  events: {
    listed_at: "2026-12-14T03:04:00+00:00",
    waiting: [{ id: "0a1b2c3d4e", day: "2026-03-02", year_stated: false, title: "Article 7", url: "https://www.eia.gov/todayinenergy/detail.php?id=7",
                quote: "The price increase followed Iran’s closure of the Strait of Hormuz on March 2.",
                commodities: ["BREPUUS", "NGHHUUS"], published_on: "2026-03-26", availability: "estimated" }],
  },
  briefings: { publishing: "off", skipped: [], trials: [] },
};

afterEach(() => vi.unstubAllGlobals());

async function signIn(password = "secret") {
  await userEvent.type(screen.getByLabelText("Password"), password);
  await userEvent.click(screen.getByRole("button", { name: "Open" }));
}

test("shows no figures and asks nothing of the API until the password is given", () => {
  const fetch = vi.fn();
  vi.stubGlobal("fetch", fetch);
  render(<DashboardPage />);
  expect(screen.queryByRole("table")).not.toBeInTheDocument();
  expect(fetch).not.toHaveBeenCalled();
});

test("sends the password in a header, never in the URL, and shows use per day", async () => {
  const fetch = vi.fn().mockReturnValue(reply(200, figures));
  vi.stubGlobal("fetch", fetch);
  render(<DashboardPage />);
  await signIn();
  const use = await screen.findByRole("table", { name: "Use per day" });
  const rows = within(use).getAllByRole("row").map((row) => row.textContent);
  expect(rows).toEqual(["Day (UTC)QuestionsVisitorsReturning", "2026-12-10320", "2026-12-11221"]);
  const [url, options] = fetch.mock.calls[0];
  expect(url).toBe("/api/dashboard");
  expect(options.headers).toEqual({ "X-Dashboard-Password": "secret" });
});

test("shows the outcomes of each day per outcome kind", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, figures)));
  render(<DashboardPage />);
  await signIn();
  const outcomes = await screen.findByRole("table", { name: "Outcomes per day" });
  const [header, first] = within(outcomes).getAllByRole("row");
  expect(within(header).getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual([
    "Day (UTC)", "Cited answer", "Evidence gap", "Refusal", "Citation failure", "Out of scope", "Capped", "Error",
  ]);
  expect(within(first).getAllByRole("cell").map((cell) => cell.textContent)).toEqual([
    "2026-12-10", "2", "0", "1", "0", "0", "0", "0",
  ]);
});

test("a locked dashboard shows the API's lockout message", async () => {
  const message = "Too many wrong passwords. The dashboard is locked for ten minutes.";
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(429, { status: "locked", message })));
  render(<DashboardPage />);
  await signIn("right-password");
  expect(await screen.findByRole("alert")).toHaveTextContent(message);
  expect(screen.queryByRole("table")).not.toBeInTheDocument();
});

test("a refused password shows no figures and says so", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(401, { status: "refused" })));
  render(<DashboardPage />);
  await signIn("guess");
  expect(await screen.findByRole("alert")).toHaveTextContent(/password was not accepted/i);
  expect(screen.queryByRole("table")).not.toBeInTheDocument();
});

test("no page of the public site links to the dashboard", () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, { sources: [], answers: [] })));
  for (const path of ["/", "/ask", "/sources", "/answers"]) {
    const { unmount } = render(<Site path={path} />);
    const links = screen.getAllByRole("link").map((link) => link.getAttribute("href"));
    expect(links.some((href) => href?.includes("dashboard"))).toBe(false);
    unmount();
  }
});

test("shows today's spend, the cost per question and the spend by model", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, figures)));
  render(<DashboardPage />);
  await signIn();
  const today = await screen.findByRole("table", { name: "Spend today" });
  expect(within(today).getAllByRole("row").map((row) => row.textContent)).toEqual([
    "Spent today (2026-12-11, UTC)$0.0062", "Cost per question$0.0031", "gpt-6-luna$0.0062",
    "Calls without a cost1",
  ]);
  const days = screen.getByRole("table", { name: "Spend per day" });
  expect(within(days).getAllByRole("row").map((row) => row.textContent)).toEqual([
    "Day (UTC)SpendCost per questionBy model", "2026-12-10$0.0123$0.0041gpt-6-luna $0.0103, rerank-v5.0-pro $0.0020",
    "2026-12-11$0.0000–",
  ]);
});

const feedback = [
  { at: "2026-12-11T10:00:00+00:00", ask_id: "ask-2", run_id: "run-2", question: "Why did diesel rise?",
    reason: "Wrong month.", stage: "evaluation", retry: "no_retry", retry_run_id: null },
  { at: "2026-12-10T09:00:00+00:00", ask_id: "ask-1", run_id: "run-1", question: "How did US gas stocks change?",
    reason: "It ignored the March figure.", stage: "retrieval", retry: "retried", retry_run_id: "run-retry" },
];

test("lists feedback newest first with its question, reason, diagnosis and retry result", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, { ...figures, feedback })));
  render(<DashboardPage />);
  await signIn();
  const list = await screen.findByRole("table", { name: "Feedback" });
  const rows = within(list).getAllByRole("row").map((row) => row.textContent);
  expect(rows).toEqual([
    "Finished (UTC)QuestionReasonDiagnosisRetry",
    "2026-12-11 10:00Why did diesel rise?Wrong month.EvaluationNo retry",
    "2026-12-10 09:00How did US gas stocks change?It ignored the March figure.RetrievalRetried",
  ]);
});

test("says when no feedback has been given", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, { ...figures, feedback: [] })));
  render(<DashboardPage />);
  await signIn();
  expect(await screen.findByText("No feedback yet.")).toBeInTheDocument();
});

test("exports the feedback with the password in a header and saves it as a file", async () => {
  const fetch = vi.fn().mockReturnValueOnce(reply(200, { ...figures, feedback }))
    .mockReturnValueOnce(Promise.resolve(new Response('{"feedback": []}', { status: 200 })));
  vi.stubGlobal("fetch", fetch);
  const createObjectURL = vi.fn().mockReturnValue("blob:feedback");
  vi.stubGlobal("URL", Object.assign(URL, { createObjectURL, revokeObjectURL: vi.fn() }));
  const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
  render(<DashboardPage />);
  await signIn();
  await userEvent.click(await screen.findByRole("button", { name: "Export feedback" }));
  const [url, options] = fetch.mock.calls[1];
  expect(url).toBe("/api/dashboard/feedback/export");
  expect(options.headers).toEqual({ "X-Dashboard-Password": "secret" });
  expect(createObjectURL).toHaveBeenCalled();
  expect(click).toHaveBeenCalled();
  click.mockRestore();
});

test("shows the median and slow-case wait, overall and per step", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, figures)));
  render(<DashboardPage />);
  await signIn();
  const speed = await screen.findByRole("table", { name: "Wait" });
  expect(within(speed).getAllByRole("row").map((row) => row.textContent)).toEqual([
    "StepHow manyMedianSlow case (95th percentile)", "Whole question530 s100 s", "Model call56 s50 s", "Search46.5 s9 s"]);
});

test("shows throughput, error rate and uptime", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, figures)));
  render(<DashboardPage />);
  await signIn();
  const service = await screen.findByRole("table", { name: "Service" });
  expect(within(service).getAllByRole("row").map((row) => row.textContent)).toEqual([
    "Questions a day2.5", "Questions an hour0.104", "Busiest hour (UTC)2026-12-10 09:00, 2 questions",
    "Error rate25% (1 of 4 runs)", "Uptime75% (3 of 4 health checks)", "Last health check (UTC)2026-12-11 12:00, passed"]);
});

test("shows escalations to the stronger model and how many ended in a cited answer", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, figures)));
  render(<DashboardPage />);
  await signIn();
  const routing = await screen.findByRole("table", { name: "Escalations" });
  expect(within(routing).getAllByRole("row").map((row) => row.textContent)).toEqual([
    "ReasonEscalatedEnded cited", "All (of 6 runs)42", "Citation repair21", "Retry21"]);
});

test("shows the last ingestion run, what it added per source, and recent failures", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, figures)));
  render(<DashboardPage />);
  await signIn();
  const last = await screen.findByRole("table", { name: "Last ingestion run" });
  expect(within(last).getAllByRole("row").map((row) => row.textContent)).toEqual([
    "Started (UTC)2026-12-14 03:00", "Ended (UTC)2026-12-14 03:04", "StatusSucceeded", "Documents added2",
    "Passages embedded14", "Spend$0.0031"]);
  const added = screen.getByRole("table", { name: "Added per source" });
  expect(within(added).getAllByRole("row").map((row) => row.textContent)).toEqual([
    "SourceDocuments addedDocuments checkedFiles", "eia_news250", "bls010"]);
  const failures = screen.getByRole("table", { name: "Recent ingestion failures" });
  expect(within(failures).getAllByRole("row").map((row) => row.textContent)).toEqual([
    "Started (UTC)StatusStepReason",
    "2026-12-12 03:00FailedcollectRuntimeError: Collecting bls failed: HTTPError: 503"]);
});

test("says when no ingestion run has been recorded", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, { ...figures, ingestion: { last: null, failures: [], measured_runs: [] } })));
  render(<DashboardPage />);
  await signIn();
  expect(await screen.findByText("No ingestion run recorded yet.")).toBeInTheDocument();
  expect(screen.queryByRole("table", { name: "Recent ingestion failures" })).not.toBeInTheDocument();
});

test("shows what each nightly step took in the last runs, side by side", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, figures)));
  render(<DashboardPage />);
  await signIn();
  const rows = (name: string) => within(screen.getByRole("table", { name })).getAllByRole("row")
    .map((row) => [...row.children].map((cell) => cell.textContent));
  await screen.findByRole("table", { name: "Time per step" });
  const header = ["Step", "2026-12-14 03:00", "2026-12-13 03:00 (interrupted)"];
  expect(rows("Time per step")).toEqual([header, ["Backup", "4.2 s", "5 s"], ["Public index", "20 min", "Not finished"]]);
  expect(rows("Peak memory per step")).toEqual([
    header, ["Backup", "0.30 GB", "0.31 GB"], ["Public index", "1.72 GB", "Not finished"], ["Server's memory", "2.00 GB", "2.00 GB"]]);
  expect(rows("Peak swap per step")).toEqual([
    header, ["Backup", "0.00 GB", "Not read"], ["Public index", "3.40 GB", "Not finished"], ["Server's swap", "4.20 GB", "4.20 GB"]]);
  expect(rows("Least memory and swap left per step")).toEqual([
    header, ["Backup", "5.64 GB", "5.50 GB"], ["Public index", "0.56 GB", "Not finished"]]);
  // The earlier run is from before the disk was measured.
  expect(rows("Least room left on the data disk per step")).toEqual([
    header, ["Backup", "11.30 GB", "Not read"], ["Public index", "2.80 GB", "Not finished"]]);
  expect(screen.getByText("Not read: the kernel does not report the swap of a process.")).toBeInTheDocument();
});

test("shows no step tables before a run has been measured", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, { ...figures, ingestion: { ...figures.ingestion, measured_runs: [] } })));
  render(<DashboardPage />);
  await signIn();
  await screen.findByRole("table", { name: "Last ingestion run" });
  expect(screen.queryByRole("table", { name: "Time per step" })).not.toBeInTheDocument();
});

test("shows today's spend against the daily cap", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, figures)));
  render(<DashboardPage />);
  await signIn();
  const cap = await screen.findByRole("table", { name: "Spend against the cap" });
  expect(within(cap).getAllByRole("row").map((row) => row.textContent)).toEqual([
    "Spent today against the cap (2026-12-11, UTC)$0.5000 of $2.00 (25%)"]);
});

test("says when today's spend cannot be read, so questions are capped", async () => {
  const unreadable = { day: "2026-12-11", cap_usd: 2, spent_usd: null, reached: true };
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, { ...figures, spend_cap: unreadable })));
  render(<DashboardPage />);
  await signIn();
  const cap = await screen.findByRole("table", { name: "Spend against the cap" });
  expect(within(cap).getByRole("row").textContent).toBe(
    "Spent today against the cap (2026-12-11, UTC)Could not be read, so new questions are capped (cap $2.00)");
});

test("shows MCP calls as their own line, apart from the site's questions", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, figures)));
  render(<DashboardPage />);
  await signIn();
  const mcp = await screen.findByRole("table", { name: "MCP calls per day" });
  expect(within(mcp).getAllByRole("row").map((row) => row.textContent)).toEqual([
    "Day (UTC)CallsCallersSearchPublishersExpansionRefusalsErrorsSpend",
    "2026-12-114231011$0.0042",
  ]);
});

test("says when no MCP calls have been made", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, { ...figures, mcp: { ...figures.mcp, days: [] } })));
  render(<DashboardPage />);
  await signIn();
  expect(await screen.findByText("No MCP calls recorded yet.")).toBeInTheDocument();
});

test("lists the dated events that wait for an answer, with the sentence, its document and its level", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, figures)));
  render(<DashboardPage />);
  await signIn();
  const table = within(await screen.findByRole("table", { name: "Dated events waiting for an answer" }));
  for (const shown of ["2026-03-02 (year inferred)", "2026-03-26", "Estimated", "Brent and US gas", "0a1b2c3d4e", figures.events.waiting[0].quote])
    expect(table.getByText(shown)).toBeInTheDocument();
  expect(table.getByRole("link", { name: "Article 7" })).toHaveAttribute("href", figures.events.waiting[0].url);
});

test("says so when no event waits, and when none were listed yet", async () => {
  for (const [listed_at, text] of [["2026-12-14T03:04:00+00:00", "No events wait for an answer."], [null, "No events listed yet."]] as const) {
    vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, { ...figures, events: { listed_at, waiting: [] } })));
    const page = render(<DashboardPage />);
    await signIn();
    expect(await screen.findByText(text)).toBeInTheDocument();
    page.unmount();
  }
});

// A night's trial as api/dashboard.py sends it (scripts/briefing/trials.py), with the invented briefing of 1 April.
const trial = {
  night: "daily-20260401T033000Z", day: "2026-04-01", state: "drafted", failed_in: null, error: null,
  publishing: "off", published: false,
  considered: { documents: [{ id: "snapshot-3", publisher: "EIA · Today in Energy", title: "Solar leads capacity additions", class: "news" }],
                figures: [], outlook_changes: [], left_out: [{ id: "snapshot-99", title: "Gas prices soar", rule: "not_official" }] },
  picked: [{ id: "pick-1", development: "Solar leads additions", question: "What leads 2026 additions?", rests_on: ["snapshot-3"], merged: [] }],
  dropped: [{ stage: "checking", what: "pick-2", reason: "the quote does not state the figure", sentences: ["Wind fell."] }],
  cost: { cap: 0.1, dollars: 0.0312, by_stage: {} }, briefing: BRIEFING, mark: null,
};

test("each trial shows its briefing with sources, what was considered, picked and dropped, its cost, and the publishing setting", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, { ...figures, briefings: { publishing: "off", skipped: [], trials: [trial] } })));
  render(<DashboardPage />);
  await signIn();
  const shown = within(await screen.findByRole("article", { name: "Trial of 2026-04-01" }));
  expect(screen.getByText(/Publishing is off: each night's briefing is a private trial/)).toBeInTheDocument();
  expect(shown.getByText(/Drafted · Cost \$0\.0312 of \$0\.10 · Private/)).toBeInTheDocument();
  expect(shown.getByText("EIA expects solar to add more generating capacity in 2026 than any other source.")).toBeInTheDocument();
  expect(shown.getByText("“Solar accounts for the largest share of planned capacity additions in 2026.”")).toBeVisible();
  expect(shown.getByText("Considered: 1 documents, 0 figures, 0 outlook changes, 1 left out")).toBeInTheDocument();
  expect(shown.getByText("Left out (not_official) · Gas prices soar")).toBeInTheDocument();
  expect(shown.getByText(/pick-1: Solar leads additions/)).toBeInTheDocument();
  expect(shown.getByText("checking · pick-2: the quote does not state the figure (“Wind fell.”)")).toBeInTheDocument();
  // No visitor reads a trial, so it offers no follow-up question.
  expect(shown.queryByRole("button", { name: "Ask a follow-up question" })).toBeNull();
});

test("a trial is marked good or not with a reason, sent with the password in a header", async () => {
  const fetch = vi.fn((url: string) => url === "/api/dashboard"
    ? reply(200, { ...figures, briefings: { publishing: "on", skipped: [], trials: [trial] } })
    : reply(200, { status: "saved", mark: { good: false, reason: "Too vague.", marked_at: "2026-12-21T09:00:00+00:00" } }));
  vi.stubGlobal("fetch", fetch);
  render(<DashboardPage />);
  await signIn();
  const shown = within(await screen.findByRole("article", { name: "Trial of 2026-04-01" }));
  expect(screen.getByText(/Publishing is on/)).toBeInTheDocument();
  const save = shown.getByRole("button", { name: "Save the mark" });
  expect(save).toBeDisabled();
  await userEvent.click(shown.getByLabelText("Not good"));
  expect(save).toBeDisabled(); // a mark needs its reason
  await userEvent.type(shown.getByLabelText("Reason"), "Too vague.");
  await userEvent.click(save);
  expect(await shown.findByRole("status")).toHaveTextContent("Marked not good on 2026-12-21 09:00.");
  const [url, options] = fetch.mock.calls[1] as unknown as [string, RequestInit];
  expect(url).toBe("/api/dashboard/briefings/daily-20260401T033000Z/mark");
  expect(options.headers).toMatchObject({ "X-Dashboard-Password": "secret" });
  expect(JSON.parse(options.body as string)).toEqual({ good: false, reason: "Too vague." });
});

test("a refused mark says why", async () => {
  vi.stubGlobal("fetch", vi.fn((url: string) => url === "/api/dashboard"
    ? reply(200, { ...figures, briefings: { publishing: "off", skipped: [], trials: [{ ...trial, mark: { good: true, reason: "Fine.", marked_at: "2026-12-20T09:00:00+00:00" } }] } })
    : reply(422, { status: "refused", message: "Give a reason, at most 2000 characters." })));
  render(<DashboardPage />);
  await signIn();
  const shown = within(await screen.findByRole("article", { name: "Trial of 2026-04-01" }));
  expect(shown.getByRole("status")).toHaveTextContent("Marked good on 2026-12-20 09:00.");
  expect(shown.getByLabelText("Good")).toBeChecked();
  await userEvent.click(shown.getByRole("button", { name: "Save the mark" }));
  expect(await shown.findByRole("alert")).toHaveTextContent("Give a reason, at most 2000 characters.");
});

test("published files left out of the public copy are named with why", async () => {
  const skipped = [{ file: "2026-12-10.json", problem: "it has no list of items" }];
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, { ...figures, briefings: { publishing: "on", skipped, trials: [] } })));
  render(<DashboardPage />);
  await signIn();
  expect(await screen.findByText("2026-12-10.json: it has no list of items")).toBeInTheDocument();
  expect(screen.getByText("No trial has been made yet.")).toBeInTheDocument();
});
