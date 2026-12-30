import type { Briefing } from "./briefing/briefing";
// The shapes the API returns (api/answer.py and api/app.py).

export type Citation = {
  ref: string;
  quote: string;
  title: string | null;
  date: string | null;
  url: string | null;
  publisher: string | null;
};

export type Claim = { label?: string; statement: string; citations: Citation[] };

/** One of the two checked figures an investigation explains, older edition first. */
export type Figure = { series_id: string; name: string; edition: string; target_period: string; unit: string; value: number;
  kind: "forecast" | "history"; file_name: string; sheet: string; cell: string; url: string };

export type Answer = {
  cutoff?: string | null;
  figures?: Figure[];
  run_id: string;
  question: string;
  // What pages show as the question: an investigation's is written for the assistant, so it has a short title; a
  // follow-up's is what the visitor typed, with the title of the change it is about.
  title: string;
  follow_up_to: string | null;
  // Only an answer has claims; the others carry a message saying why there is none. A clarify run's message is the
  // clarifying question the visitor is asked before the question is answered.
  kind: "answer" | "refusal" | "citation_failure" | "out_of_scope" | "declined" | "clarify";
  claims: Claim[];
  gap: string | null;
  message: string | null;
  // How many statements were taken out because the sources they cite do not give their figures or dates.
  left_out?: number;
  // The detail a clarify run asks for (place), and the visitor's reply an answer was given with.
  detail_kind?: string | null;
  detail_reply?: string | null;
};

// A finished answer read by its share link (/api/answers/{id}); `answered_at` is an ISO time. A retry's answer, streamed
// after feedback, has none.
export type SharedAnswer = Answer & { id: string; answered_at?: string | null };

// One entry of the shared answers list (/api/answers), newest first; `answered_at` is an ISO time.
export type SharedListEntry = { id: string; question: string; title: string; follow_up_to: string | null; answered_at: string };

// A run's progress: step names and safe labels only (api/progress.py).
export type Search = { publisher: string | null; months: string[] };

// "investigate" and "retry" are the steps after a visitor's feedback.
export type Step =
  | { step: "start" | "read" | "check" | "investigate" | "retry" }
  | { step: "search"; searches: Search[] };

export type End =
  | { status: "finished"; kind: Answer["kind"] }
  | { status: "failed"; message: string };

// The stream of one run: progress steps, then the verified answer without its claims, each claim, then end.
export type RunEvent =
  | { event: "progress"; data: Step }
  | { event: "answer"; data: Answer }
  | { event: "claim"; data: Claim }
  | { event: "end"; data: End };

// After feedback: the investigator's stage (a fixed vocabulary) and what the assistant did next.
export type Stage = "retrieval" | "reranking" | "answer_citation" | "evaluation" | "healthy" | "insufficient_evidence";
export type Outcome = "retried" | "no_retry" | "kept_first" | "retry_failed";
export type Diagnosis = { stage: Stage | null; outcome: Outcome };

// The stream of one piece of feedback: progress, the diagnosis, a retry's answer (with its own ID) claim by claim, then end.
export type FeedbackEvent =
  | { event: "progress"; data: Step }
  | { event: "diagnosis"; data: Diagnosis }
  | { event: "answer"; data: SharedAnswer }
  | { event: "claim"; data: Claim }
  | { event: "end"; data: { status: "finished"; outcome: Outcome } | { status: "failed"; message: string } };

// One entry of the Sources page (api/sources.py); licence and credit are null where the registry records none.
// latest_release is the date of the publisher's latest release in the served index, null before it holds any.
// `search` is whether the Research Assistant can search its documents ("paused" while they are withheld), `shown` what
// the pages show of it, `figures` names the data series among that, and `not_shown` names what they have but do not show at the moment.
export type Source = {
  id: string;
  publisher: string;
  licence: string | null;
  credit: string | null;
  terms_url: string | null;
  latest_release: string | null;
  collected_through?: string | null;
  search?: "yes" | "paused" | "no";
  shown?: ("figures" | "headlines")[];
  figures?: string[];
  not_shown?: string[];
};

export type SourcesResponse = {
  newest_edition?: string | null;
  latest_observation?: string | null;
  observed_through?: Record<string, string>;
  /** The series whose latest observations were taken off the site. */
  not_shown?: string[];
  sources: Source[];
  last_run?: {
    day: string;
    finished_at: string | null;
    status: "succeeded" | "partial" | "failed" | "capped" | "blocked" | "interrupted";
  } | null;
};

// One day of the dashboard (api/dashboard.py): use, and the count of each outcome kind.
// What a day's questions cost, in dollars; a capped question or a run that raised costs nothing and is not averaged in.
export type Money = {
  spend_usd: number;
  questions_costed: number;
  cost_per_question_usd: number | null;
  spend_by_model: Record<string, number>;
  // Calls neither the gateway nor a price list could cost, left out of spend_usd.
  unpriced_calls: number;
};

export type DashboardDay = Money & {
  day: string;
  questions: number;
  visitors: number;
  returning_visitors: number;
  outcomes: Record<string, number>;
  feedback: number;
};

// A visitor's feedback as the weekly review reads it: retry is no_retry, retried, kept_first, retry_failed or failed.
export type FeedbackReview = {
  at: string;
  ask_id: string;
  run_id: string | null;
  question: string | null;
  reason: string | null;
  stage: string | null;
  retry: string;
  retry_run_id: string | null;
};

// A wait's median and slow case (95th percentile, nearest rank); null when nothing ran.
export type Waits = { count: number; median_seconds: number | null; p95_seconds: number | null };

export type Service = {
  throughput: { questions: number; days: number; per_day: number | null; per_hour: number | null;
                busiest_hour: { hour: string; questions: number } | null };
  errors: { ran: number; errors: number; error_rate: number | null };
  uptime: { checks: number; passed: number; uptime: number | null; last_check: string | null; last_ok: boolean | null };
};

// Escalations to the stronger model, by reason (citation_repair or retry), and how many ended in a cited answer.
export type Routing = {
  ran: number;
  escalated: number;
  cited: number;
  by_reason: Record<string, { escalated: number; cited: number }>;
};

// A daily ingestion run as its report step recorded it; step and reason name what stopped a run that did not succeed.
export type IngestionRun = {
  version: string | null;
  day: string | null;
  started_at: string | null;
  ended_at: string | null;
  status: string;
  step: string | null;
  reason: string | null;
  documents_added: number | null;
  passages_embedded: number | null;
  spend_usd: number | null;
  added: Record<string, { documents?: number; checked?: number; files?: number }>;
};

// A dated event EIA reports, waiting for Karim's yes or no (scripts/dated_events): no other page shows it.
export type DatedEvent = {
  id: string;
  day: string;
  year_stated: boolean; // false when EIA gave no year and it was read from the document's date
  commodities: string[]; // series codes: BREPUUS (Brent), NGHHUUS (US gas)
  quote: string;
  title: string;
  url: string;
  published_on: string;
  availability: "confirmed" | "estimated" | "unknown";
};

// What one step of a run took. A figure the machine does not report is null, with the reason in unread; a step that did
// not run, or that the run was killed in, has none of them.
export type MeasuredStep = {
  step: string;
  outcome: string;
  seconds?: number;
  peak_memory_bytes?: number | null;
  peak_swap_bytes?: number | null;
  least_free_bytes?: number | null;
  least_disk_bytes?: number | null;  // absent from runs before it was added
  unread?: Record<string, string>;
};

export type MeasuredRun = {
  version: string | null;
  started_at: string | null;
  status: string;
  machine: { memory_bytes: number | null; swap_bytes: number | null } | null;
  steps: MeasuredStep[];
};

export type Dashboard = {
  outcome_kinds: string[];
  days: DashboardDay[];
  today: Money & { day: string };
  speed: { overall: Waits; steps: Record<string, Waits> };
  service: Service;
  routing: Routing;
  ingestion: { last: IngestionRun | null; failures: IngestionRun[]; measured_runs: MeasuredRun[] };
  // Today's spend as the cap counts it (the gateway's when it is on); null when it cannot be read, which caps.
  spend_cap: { day: string; cap_usd: number; spent_usd: number | null; reached: boolean };
  feedback: FeedbackReview[];
  events: { listed_at: string | null; waiting: DatedEvent[] };
  mcp: { kinds: string[]; outcome_kinds: string[]; days: McpDay[] };
  // `skipped`: published files the public copy leaves out because they are not whole briefings.
  briefings: { publishing: "on" | "off"; skipped: { file: string; problem: string }[]; trials: Trial[] };
};

// A night's briefing as Karim reads it before anyone else (scripts/briefing/trials.py): its briefing as it would be
// published (null when nothing was drafted), what its list considered, what it picked and set aside, and its cost.
export type TrialMark = { good: boolean; reason: string; marked_at: string };
export type Trial = {
  night: string;
  day: string;
  state: string;
  failed_in: string | null;
  error: string | null;
  publishing: "on" | "off" | null;
  published: boolean;
  considered: {
    documents: { id: string; publisher: string | null; title: string | null; class: string | null }[];
    figures: { id: string; new: boolean | null }[];
    outlook_changes: { id: string; headline: string | null }[];
    left_out: { id: string; title: string | null; rule: string | null }[];
  };
  picked: { id: string; development: string; question: string; rests_on: string[]; merged: string[] }[];
  dropped: { stage: string; what: string; reason: string; sentences?: string[] }[];
  cost: { cap: number; dollars: number | null; by_stage?: Record<string, number>; unreadable?: string } | null;
  briefing: Briefing | null;
  mark: TrialMark | null;
};

// A day of calls to the MCP server, apart from the site's questions: refusals are screened or capped calls.
export type McpDay = {
  day: string;
  calls: number;
  callers: number;
  by_kind: Record<string, number>;
  outcomes: Record<string, number>;
  refusals: number;
  spend_usd: number;
};

// A passage the answer cited, for the citation viewer (/api/runs/{id}/citations/{ref}): the text the run saved for it,
// screened, and where it comes from. The page highlights the clicked citation's own quote.
export type CitedPassage = {
  text: string;
  title: string | null;
  date: string | null;
  url: string | null;
  publisher: string | null;
  // A cited table-row passage's whole table, one string per row, screened; absent for any other passage.
  table?: string[];
};
