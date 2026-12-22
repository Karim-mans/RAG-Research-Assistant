import { render, screen, within } from "@testing-library/react";
import { Site } from "./Site";
import { SourcesPage } from "./SourcesPage";

function reply(status: number, body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }));
}

const ons = {
  id: "ons",
  publisher: "Office for National Statistics",
  licence: "Open Government Licence v3.0",
  credit: "Office for National Statistics. Contains public sector information licensed under the Open Government Licence v3.0.",
  terms_url: "https://www.ons.gov.uk/help/terms-conditions",
  latest_release: "2026-12-11",
};

afterEach(() => vi.unstubAllGlobals());

test("lists each source the API returns with its licence, credit line and terms link", async () => {
  const fetch = vi.fn().mockReturnValue(reply(200, { sources: [ons] }));
  vi.stubGlobal("fetch", fetch);
  render(<SourcesPage />);
  const entry = await screen.findByRole("listitem", { name: "Office for National Statistics" });
  expect(entry).toHaveTextContent("Open Government Licence v3.0");
  expect(entry).toHaveTextContent(ons.credit);
  expect(within(entry).getByRole("link", { name: /terms/i })).toHaveAttribute("href", ons.terms_url);
  expect(fetch).toHaveBeenCalledWith("/api/sources");
  expect(screen.queryByRole("region", { name: "Forecast data" })).toBeNull();
});

test("shows the date of each publisher's latest release, or says there is none yet", async () => {
  const bls = { ...ons, id: "bls", publisher: "Bureau of Labor Statistics", latest_release: null };
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, { sources: [ons, bls] })));
  render(<SourcesPage />);
  const entry = await screen.findByRole("listitem", { name: "Office for National Statistics" });
  expect(entry).toHaveTextContent("Latest release: 11 December 2026");
  expect(screen.getByRole("listitem", { name: "Bureau of Labor Statistics" })).toHaveTextContent(
    "Latest release: none yet",
  );
});

test("states the site is independent", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, { sources: [] })));
  render(<SourcesPage />);
  expect(screen.getByText(/independent project/i)).toHaveTextContent(/not endorsed by any publisher/i);
});

test("says so when the list cannot be loaded", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(500, {})));
  render(<SourcesPage />);
  expect(await screen.findByRole("alert")).toHaveTextContent(/could not be loaded/i);
});

test("the question page links to the Sources page", () => {
  render(<Site path="/ask" />);
  for (const link of screen.getAllByRole("link", { name: "Sources" })) expect(link).toHaveAttribute("href", "/sources");
});

test("a failed check keeps the previous collection date separate from the release", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, {
    last_run: { day: "2026-12-15", finished_at: "2026-12-15T00:15:00+02:00", status: "failed" },
    sources: [{ ...ons, collected_through: "2026-12-14" }],
  })));
  render(<SourcesPage />);
  await screen.findByText("Nightly update failed");
  const status = screen.getByRole("status");
  expect(status).toHaveTextContent("Nightly update failed");
  expect(status).toHaveTextContent("14 December 2026 at 22:15 UTC");
  const entry = screen.getByRole("listitem");
  expect(entry).toHaveTextContent("Latest release: 11 December 2026");
  expect(entry).toHaveTextContent("Checked through: 14 December 2026");
});

test("no recorded run or collection date is distinct from a successful update", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, {
    last_run: null, sources: [{ ...ons, collected_through: null }],
  })));
  render(<SourcesPage />);
  expect(await screen.findByText("No nightly update recorded yet.")).toBeVisible();
  expect(screen.getByRole("listitem")).toHaveTextContent("Checked through: none yet");
});

test.each([
  ["succeeded", "Nightly update finished"],
  ["partial", "Nightly update finished, but some sources could not be updated"],
  ["blocked", "Nightly update did not run"],
  ["interrupted", "Nightly update was interrupted"],
  ["capped", "Nightly update stopped at its spending limit"],
])("reports a %s run in plain words without guessing publisher coverage", async (status, said) => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, {
    last_run: { day: "2026-12-15", finished_at: "2026-12-15T04:10:00Z", status },
    sources: [ons],
  })));
  render(<SourcesPage />);
  expect(await screen.findByText(said)).toBeVisible();
  expect(screen.getByRole("listitem")).toHaveTextContent("Checked through: none yet");
});

test("a missing finish time does not turn into a date in 1970", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, {
    last_run: { day: "2026-12-15", status: "interrupted", finished_at: null }, sources: [ons],
  })));
  render(<SourcesPage />);
  expect(await screen.findByText("Finish time unavailable")).toBeVisible();
});

test("an outlook and its four observation dates stay distinct after a failed update", async () => {
  const request = vi.fn().mockReturnValue(reply(200, {
    sources: [ons], newest_edition: "2026-03", latest_observation: "2026-04-09",
    observed_through: { NGHHUUS: "2026-04-08", BREPUUS: "2026-04-09", WTIPUUS: "2026-04-07", NGWGPUS: "2026-04-03" },
    last_run: { status: "failed", finished_at: "2026-04-10T03:04:00Z" },
  }));
  vi.stubGlobal("fetch", request);
  render(<SourcesPage />);
  const panel = await screen.findByRole("region", { name: "Forecast data" });
  expect(panel).toHaveTextContent("March 2026");
  for (const [label, day] of [
    [/Henry Hub natural gas/, "8 April 2026"],
    [/Brent crude oil/, "9 April 2026"],
    [/WTI crude oil/, "7 April 2026"],
    [/Working gas in storage/, "3 April 2026"],
  ] as const) {
    expect(within(panel).getByText(label).nextElementSibling).toHaveTextContent(day);
  }
  expect(panel).toHaveTextContent(/U.S. Energy Information Administration/);
  expect(panel).toHaveTextContent(/Public domain/);
  expect(screen.getByRole("status")).toHaveTextContent("Nightly update failed");
  expect(request).toHaveBeenCalledTimes(1);
});

test("a price observation never supplies a missing storage date", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, {
    sources: [], newest_edition: "2026-04", latest_observation: "2026-04-09",
    observed_through: { BREPUUS: "2026-04-09" },
  })));
  render(<SourcesPage />);
  const panel = await screen.findByRole("region", { name: "Forecast data" });
  expect(within(panel).getAllByText("None yet")).toHaveLength(3);
  expect(within(panel).getByText("9 April 2026")).toBeVisible();
});

test("a series taken off the site is said to be not shown, not to have no observations", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, {
    sources: [], newest_edition: "2026-04", latest_observation: "2026-04-09",
    observed_through: { BREPUUS: "2026-04-09" }, not_shown: ["NGHHUUS"],
  })));
  render(<SourcesPage />);
  const panel = await screen.findByRole("region", { name: "Forecast data" });
  expect(within(panel).getByText(/Henry Hub natural gas/).nextElementSibling).toHaveTextContent("Not shown on this site at present");
  expect(within(panel).getAllByText("None yet")).toHaveLength(2);
});

test("a release without forecasts keeps publisher information available", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, {
    sources: [ons], newest_edition: null, latest_observation: null, observed_through: {},
  })));
  render(<SourcesPage />);
  expect(await screen.findByText("Forecast data is unavailable for this release.")).toBeVisible();
  expect(screen.getByText(ons.publisher)).toBeVisible();
});
