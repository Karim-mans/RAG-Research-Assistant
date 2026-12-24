import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { ForecastExplorerPage } from "./ForecastExplorerPage";
import index from "./fixtures/index.json";
import series from "./fixtures/NGHHUUS.json";

const claim = { statement: "Demand rose.", label: "Other supporting evidence", citations: [] };
const answer = { kind: "answer", claims: [], cutoff: "2026-04-07", figures: [] };
function open(query: string, enabled = true, failed = false, file: unknown = series,
  followUp: (() => Response) | null = null, first?: (url: string) => Response | undefined) {
  history.replaceState(null, "", "/forecasts?" + query);
  const request = vi.fn(async (url: string, options?: RequestInit) => {
    const answered = first?.(url);
    if (answered) return answered;
    if (url.endsWith("/current.json")) return Response.json({ version: "one" });
    if (url.endsWith("index.json")) return Response.json(index);
    if (url === "/api/investigations" && !options?.method) return Response.json({ available: enabled });
    if (url.endsWith("NGHHUUS.json")) return Response.json(file);
    if (url.endsWith("/investigations/saved")) return Response.json({ id: null });
    if (url.endsWith("/follow-up")) return followUp ? followUp() : Response.json({ message: "Daily limit reached." }, { status: 429 });
    if (options?.method === "POST") return Response.json({ id: "saved", reused: true });
    if (failed && url.endsWith("/events")) return new Response('event: end\ndata: {"status":"failed","message":"Run stopped."}\n\n');
    if (url.endsWith("/events")) return new Response([
      ["answer", { ...answer, question: "As asked", follow_up_to: null,
        title: url.includes("/follow") ? "Follow-up asked" : "Investigation asked" }],
      ["claim", claim], ["end", { status: "finished", kind: "answer" }],
    ].map(([event, data]) => "event: " + event + "\ndata: " + JSON.stringify(data) + "\n\n").join(""));
    throw Error(url);
  });
  vi.stubGlobal("fetch", request);
  render(<ForecastExplorerPage />);
  return request;
}
// What the page posts for the April 2026 revision, the key its run ID is remembered under.
function revisionTarget() {
  return { series_id: "NGHHUUS", target_period: "2026-04", kind: "revision",
    from_edition: "2026-03", to_edition: "2026-04", expected_cutoff: "2026-04-07",
    expected_cells: series.editions.slice(-2).map(({ released_on, file_name, sheet, values }) => {
      const { cell, value } = values.find(v => v.period === "2026-04")!;
      return { released_on, file_name, sheet, cell, value };
    }) };
}
// The requests that could start a run: looking for a saved explanation never does.
const runsAsked = (request: ReturnType<typeof open>) => request.mock.calls.filter(([url, options]) =>
  options?.method === "POST" && !url.endsWith("/saved"));
afterEach(() => { sessionStorage.clear(); vi.unstubAllGlobals(); history.replaceState(null, "", "/"); });

test("a revision checks both displayed cells, replays its cited result and keeps it on a refused follow-up", async () => {
  const request = open("point=2026-04");
  const button = await screen.findByRole("button", { name: "Investigate this change" });
  const posts = () => runsAsked(request);
  expect(posts()).toHaveLength(0);
  await userEvent.click(button);
  expect(await screen.findByText(claim.statement)).toBeVisible();
  expect(screen.getByText(claim.label)).toBeVisible();
  expect(screen.getByText(/Using documents up to 7 April 2026/)).toBeVisible();
  expect(screen.getByRole("link", { name: "Link to this answer" })).toHaveAttribute("href", "/answers/saved");
  const change = { series_id: "NGHHUUS", target_period: "2026-04", kind: "revision",
    from_edition: "2026-03", to_edition: "2026-04", expected_cutoff: "2026-04-07",
    expected_cells: series.editions.slice(-2).map(({ released_on, file_name, sheet, values }) => {
      const { cell, value } = values.find(v => v.period === "2026-04")!;
      return { released_on, file_name, sheet, cell, value };
    }) };
  expect(JSON.parse(String(posts()[0][1]?.body))).toEqual(change);
  await userEvent.type(screen.getByLabelText("Follow-up question"), "Why?");
  await userEvent.click(screen.getByRole("button", { name: "Ask follow-up" }));
  expect(await screen.findByText("Daily limit reached.")).toBeVisible();
  expect(JSON.parse(String(posts()[1][1]?.body))).toEqual({ ...change, question: "Why?" });
  expect(screen.getByText(claim.statement)).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "Previous edition" }));
  expect(screen.queryByText(claim.statement)).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Next edition" }));
  await userEvent.click(await screen.findByRole("button", { name: "Resume investigation" }));
  expect(await screen.findByText(claim.statement)).toBeVisible();
  expect(posts()).toHaveLength(2);
});

test("a screen reader is told that an investigation has answered, and the keyboard's place moves on to it", async () => {
  open("point=2026-04");
  const button = await screen.findByRole("button", { name: "Investigate this change" });
  const status = document.querySelector(".investigate .read-out")!;
  expect(status).toBeEmptyDOMElement();
  button.focus();
  await userEvent.keyboard("{Enter}");
  const statement = await screen.findByText(claim.statement);
  await waitFor(() => expect(status).toHaveTextContent("The answer is ready."));
  expect(document.activeElement).not.toBe(document.body);
  expect(document.activeElement).toContainElement(statement);
});

test("a saved explanation shows at once, with follow-ups and without a button or a run", async () => {
  const request = open("point=2026-04", true, false, series, null, url =>
    url.endsWith("/investigations/saved") ? Response.json({ id: "saved" }) : undefined);
  expect(await screen.findByText(claim.statement)).toBeVisible();
  expect(screen.getByText("Investigation asked")).toBeVisible();
  expect(screen.getByLabelText("Follow-up question")).toBeVisible();
  expect(screen.getByText(/may appear in Shared Research\. Leave out personal details\./)).toBeVisible();
  expect(screen.queryByRole("button", { name: /investigat/i })).toBeNull();
  expect(runsAsked(request)).toHaveLength(0);
  const [, look] = request.mock.calls.find(([url]) => url.endsWith("/saved"))!;
  expect(JSON.parse(String(look?.body))).toEqual(revisionTarget());
});

test.each([429, 500])("a look for a saved explanation that fails (%s) leaves the button", async status => {
  open("point=2026-04", true, false, series, null, url =>
    url.endsWith("/investigations/saved") ? Response.json({ message: "No." }, { status }) : undefined);
  expect(await screen.findByRole("button", { name: "Investigate this change" })).toBeVisible();
  expect(screen.queryByRole("alert")).toBeNull();
});

test("errors require reveal and first-reported, when its value differs, uses its own cutoff", async () => {
  // In the fixture the first-reported and latest outcomes of January 2026 differ only by edition.
  const differing = { ...series, errors: series.errors.map(e => e.edition === "2026-01" && e.period === "2026-01"
    ? { ...e, first_reported: { ...e.first_reported, error: 0.05 } } : e) };
  const request = open("edition=2026-01&point=2026-01", true, false, differing);
  await screen.findByRole("region", { name: "Point details" });
  expect(screen.queryByText("Investigate this change")).toBeNull();
  await userEvent.click(screen.getByLabelText("Reveal what happened"));
  await userEvent.selectOptions(screen.getByLabelText("Change to investigate"), "1");
  await userEvent.click(await screen.findByRole("button", { name: "Investigate this change" }));
  const post = runsAsked(request)[0];
  expect(JSON.parse(String(post[1]?.body))).toMatchObject({ kind: "forecast_error", from_edition: "2026-01",
    to_edition: "2026-02", expected_cutoff: "2026-02-10" });
});

test.each([
  ["2026-02", "1", "2026-02"],  // the first-reported outcome the link names
  ["2026-03", "0", "2026-04"],  // once the latest, replaced since: the error against today's latest
])("a link to an explained error (outcome %s) offers that error first", async (outcome, choice, edition) => {
  const differing = { ...series, errors: series.errors.map(e => e.edition === "2026-01" && e.period === "2026-01"
    ? { ...e, first_reported: { ...e.first_reported, error: 0.05 } } : e) };
  const request = open("edition=2026-01&point=2026-01&reveal=1&outcome=" + outcome, true, false, differing);
  await userEvent.click(await screen.findByRole("button", { name: "Investigate this change" }));
  expect(screen.getByLabelText("Change to investigate")).toHaveValue(choice);
  expect(JSON.parse(String(runsAsked(request)[0][1]?.body))).toMatchObject({ kind: "forecast_error", to_edition: edition });
});

test("a link to an explained error puts it before the edition's own change at that month", async () => {
  // The February edition also revised its March 2026 forecast.
  const request = open("edition=2026-02&point=2026-03&reveal=1&outcome=2026-04");
  await userEvent.click(await screen.findByRole("button", { name: "Investigate this change" }));
  expect(JSON.parse(String(runsAsked(request)[0][1]?.body))).toMatchObject({ kind: "forecast_error" });
});

test("a first-reported outcome with the latest's value is not offered separately", async () => {
  open("edition=2026-01&point=2026-01");
  await screen.findByRole("region", { name: "Point details" });
  await userEvent.click(screen.getByLabelText("Reveal what happened"));
  expect(await screen.findByText(/Error vs latest/)).toBeVisible();
  expect(screen.queryByLabelText("Change to investigate")).toBeNull();
  expect(screen.queryByText(/Error vs first reported/)).toBeNull();
});

test("a follow-up is remembered apart, and a remembered investigation is resumed rather than started again", async () => {
  const request = open("point=2026-04", true, false, series, () => Response.json({ id: "follow", reused: false }, { status: 202 }));
  await userEvent.click(await screen.findByRole("button", { name: "Investigate this change" }));
  expect(await screen.findByText("Investigation asked")).toBeVisible();
  await userEvent.type(screen.getByLabelText("Follow-up question"), "Did storage matter?");
  await userEvent.click(screen.getByRole("button", { name: "Ask follow-up" }));
  expect(await screen.findByText("Follow-up asked")).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "Previous edition" }));
  await userEvent.click(screen.getByRole("button", { name: "Next edition" }));
  // Only Resume is offered, so returning never spends another question by mistake.
  expect(await screen.findByRole("button", { name: "Resume investigation" })).toBeVisible();
  expect(screen.queryByRole("button", { name: "Investigate this change" })).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Resume investigation" }));
  expect(await screen.findByText("Investigation asked")).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "Resume follow-up" }));
  expect(await screen.findByText("Follow-up asked")).toBeVisible();
  expect(runsAsked(request)).toHaveLength(2);
});

test("checked figures are shown as the Explorer formats them", async () => {
  const figure = { name: "Henry Hub natural gas spot price", edition: "2026-04", target_period: "2026-04",
    unit: "dollars per million Btu", value: 5, file_name: "apr26_base.xlsx", sheet: "2tab", cell: "F8",
    url: "https://www.eia.gov/outlooks/steo/archives/apr26_base.xlsx" };
  answer.figures = [figure] as never;
  try {
    open("point=2026-04");
    await userEvent.click(await screen.findByRole("button", { name: "Investigate this change" }));
    expect(await screen.findByText(/\$5\.00 per million Btu/)).toBeVisible();
  } finally {
    answer.figures = [];
  }
});

test("a realisation of size zero is still offered for investigation", async () => {
  // March 2026: forecast in the March edition and recorded at exactly the same value in April.
  const march = series.editions.find(e => e.edition === "2026-03")!.values.find(v => v.period === "2026-03")!.value;
  const zero = { ...series,
    editions: series.editions.map(e => e.edition !== "2026-04" ? e : {
      ...e, values: e.values.map(v => v.period === "2026-03" ? { ...v, value: march } : v) }),
    changes: series.changes.map(c => c.period === "2026-03" && c.to_edition === "2026-04" ? { ...c, size: 0 } : c) };
  const request = open("point=2026-03", true, false, zero);
  await userEvent.click(await screen.findByRole("button", { name: "Investigate this change" }));
  const post = runsAsked(request)[0];
  const body = JSON.parse(String(post[1]?.body));
  expect(body).toMatchObject({ kind: "realisation", target_period: "2026-03", from_edition: "2026-03", to_edition: "2026-04" });
  expect(body.expected_cells.map((c: { value: number }) => c.value)).toEqual([march, march]);
});

test.each([
  ["a new investigation", false],
  ["a resumed investigation", true],
])("%s keeps its ID through a dropped connection and resumes without another question", async (_, resumed) => {
  let drops = 1;
  if (resumed) sessionStorage.setItem("investigation:" + JSON.stringify(revisionTarget()), "saved");
  const request = open("point=2026-04", true, false, series, null, url => {
    if (url.endsWith("/events") && drops > 0) { drops--; return new Response(null, { status: 502 }); }
    if (url === "/api/runs/saved") return Response.json({ id: "saved", status: "running" }, { status: 202 });
  });
  await userEvent.click(await screen.findByRole("button", { name: resumed ? "Resume investigation" : "Investigate this change" }));
  expect(await screen.findByText(/connection was lost/)).toBeVisible();
  await userEvent.click(screen.getByRole("button", { name: "Resume investigation" }));
  expect(await screen.findByText(claim.statement)).toBeVisible();
  expect(runsAsked(request)).toHaveLength(resumed ? 0 : 1);
});

test("a remembered run the server no longer knows is forgotten so it can be started again", async () => {
  sessionStorage.setItem("investigation:" + JSON.stringify(revisionTarget()), "gone");
  open("point=2026-04", true, false, series, null, url => {
    if (url.includes("/gone")) return new Response(null, { status: 404 });
  });
  await userEvent.click(await screen.findByRole("button", { name: "Resume investigation" }));
  expect(await screen.findByText(/no longer available/)).toBeVisible();
  expect(screen.getByRole("button", { name: "Investigate this change" })).toBeVisible();
  expect(sessionStorage.length).toBe(0);
});

test("older servers leave point details available without a dead button", async () => {
  open("point=2026-04", false);
  await screen.findByRole("region", { name: "Point details" });
  expect(screen.queryByText("Investigate this change")).toBeNull();
});

test("while a data series is off the point keeps its figures and says why there is no investigation", async () => {
  const message = "Investigations are paused while a data series is not shown on this site.";
  const request = open("point=2026-04", true, false, series, null,
    url => url === "/api/investigations" ? Response.json({ available: false, message }) : undefined);
  expect(await screen.findByText(message)).toHaveAttribute("role", "status");
  expect(screen.getByRole("region", { name: "Point details" })).toBeVisible();
  expect(screen.queryByRole("button", { name: /Investigate/ })).toBeNull();
  expect(request.mock.calls.some(([, options]) => options?.method === "POST")).toBe(false);
});

test("a terminal failure removes the resume shortcut", async () => {
  open("point=2026-04", true, true);
  await userEvent.click(await screen.findByRole("button", { name: "Investigate this change" }));
  expect(await screen.findByText("Run stopped.")).toBeVisible();
  expect(screen.queryByText("Resume investigation")).toBeNull();
  expect(sessionStorage.length).toBe(0);
});

const paused = () => Response.json({ status: "paused",
  message: "This part of the site is paused for the nightly update. It should be back at about 05:05 UTC." }, { status: 503 });

test("during the nightly update the point keeps its figures and the investigation says it is paused", async () => {
  const request = open("point=2026-04", true, false, series, null, url => url === "/api/investigations" ? paused() : undefined);
  expect(await screen.findByText(/paused for the nightly update.*05:05 UTC/)).toHaveAttribute("role", "status");
  expect(screen.getByLabelText("Edition")).toBeVisible();
  expect(screen.queryByRole("button", { name: /Investigate/ })).toBeNull();
  expect(request.mock.calls.some(([, options]) => options?.method === "POST")).toBe(false);
});

test("an investigation the nightly update interrupts says so and can be resumed", async () => {
  open("point=2026-04", true, false, series, null, url => url.includes("/api/runs/") ? paused() : undefined);
  await userEvent.click(await screen.findByRole("button", { name: "Investigate this change" }));
  expect(await screen.findByText(/paused for the nightly update/)).toBeVisible();
  expect(screen.getByRole("button", { name: "Resume investigation" })).toBeEnabled();
});
