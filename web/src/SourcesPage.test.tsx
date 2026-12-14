import { render, screen, within } from "@testing-library/react";
import { App } from "./App";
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

test("states the site is independent and not financial advice", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(200, { sources: [] })));
  render(<SourcesPage />);
  expect(screen.getByText(/independent project/i)).toHaveTextContent(/not endorsed by any publisher/i);
  expect(screen.getByText(/not financial advice/i)).toBeInTheDocument();
});

test("says so when the list cannot be loaded", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(500, {})));
  render(<SourcesPage />);
  expect(await screen.findByRole("alert")).toHaveTextContent(/could not be loaded/i);
});

test("the question page links to the Sources page", () => {
  render(<App />);
  expect(screen.getByRole("link", { name: "Sources" })).toHaveAttribute("href", "/sources");
});
