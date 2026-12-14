import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "./App";
import { DashboardPage } from "./DashboardPage";
import { SharedAnswersPage } from "./SharedAnswersPage";
import { SourcesPage } from "./SourcesPage";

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
  feedback: [],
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

test("a refused password shows no figures and says so", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(401, { status: "refused" })));
  render(<DashboardPage />);
  await signIn("guess");
  expect(await screen.findByRole("alert")).toHaveTextContent(/password was not accepted/i);
  expect(screen.queryByRole("table")).not.toBeInTheDocument();
});

test("no page of the public site links to the dashboard", () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, { sources: [], answers: [] })));
  for (const page of [<App />, <SourcesPage />, <SharedAnswersPage />]) {
    const { unmount } = render(page);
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
