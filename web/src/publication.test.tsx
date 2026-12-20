// The data files are published one complete version at a time (scripts/deploy/publish.py). A page that is open through a
// switch, a rollback or the removal of its version shows one version only, and no error.
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Site } from "./Site";

const FIXTURES = import.meta.glob("./forecast/fixtures/*.json", { eager: true, import: "default" }) as Record<string, object>;

/** The fixture file with its version beside every series' name, so that a page shows which version it read. */
function file(version: string, name: string) {
  if (name === "cards.json") return { format: "steo-cards/1", built_at: "2026-04-08T03:00:00Z", cards: [] };
  if (name === "documents.json") return { format: "new-documents/1", collected_on: version === "one" ? "2026-04-08" : "2026-05-08", publishers: [] };
  const data = FIXTURES[`./forecast/fixtures/${name}`];
  return data && JSON.parse(JSON.stringify(data).replace(/"label":"([^"]+)"/g, `"label":"$1 (${version})"`));
}

/** The web server with these versions published; the pointer names the last one until `point` moves it. */
function serve(...versions: string[]) {
  const site = { versions, pointer: versions.at(-1)!, requested: [] as string[],
    switchTo(version: string) { site.pointer = version; if (!site.versions.includes(version)) site.versions.push(version); },
    remove(version: string) { site.versions = site.versions.filter(v => v !== version); } };
  vi.stubGlobal("fetch", async (url: string) => {
    if (!url.startsWith("/api/forecasts/")) return Response.json({ available: false });
    const [version, name] = url.slice("/api/forecasts/".length).split("/");
    if (version === "current.json") return Response.json({ version: site.pointer });
    site.requested.push(`${version}/${name}`);
    const found = site.versions.includes(version) && file(version, name);
    return found ? Response.json(found) : new Response(null, { status: 404 });
  });
  return site;
}
const chart = (name: RegExp) => screen.findByRole("group", { name });

beforeEach(() => history.replaceState(null, "", "/forecasts"));
afterEach(() => { vi.unstubAllGlobals(); history.replaceState(null, "", "/"); });

test("a page open through a switch changes series and edition within the version it opened", async () => {
  const site = serve("one");
  render(<Site path="/forecasts" />);
  await chart(/Henry Hub .*\(one\)/);
  site.switchTo("two");
  await userEvent.selectOptions(screen.getByLabelText("Series"), "BREPUUS");
  await chart(/Brent .*\(one\)/);
  await userEvent.selectOptions(screen.getByRole("combobox", { name: "Edition" }), "2026-03");
  await chart(/^March 2026 edition, Brent .*\(one\)/);
  expect(site.requested.filter(name => !name.startsWith("one/"))).toEqual([]);
});

test("a page whose version is gone starts again when the visitor comes back to it, and any other page stays as it is", async () => {
  const site = serve("one");
  render(<Site path="/forecasts" />);
  await chart(/Henry Hub .*\(one\)/);
  site.switchTo("two");
  site.requested = [];
  window.dispatchEvent(new Event("focus"));
  await vi.waitFor(() => expect(site.requested).toEqual(["one/index.json"]));
  expect(screen.queryByText(/\(two\)/)).toBeNull();
  site.remove("one");
  window.dispatchEvent(new Event("focus"));
  await chart(/Henry Hub .*\(two\)/);
  expect(screen.queryByRole("alert")).toBeNull();
});

test("a page whose version is gone starts again from the current one, on the series the visitor chose", async () => {
  const site = serve("one");
  render(<Site path="/forecasts" />);
  await chart(/Henry Hub .*\(one\)/);
  site.switchTo("two");
  site.remove("one");
  await userEvent.selectOptions(screen.getByLabelText("Series"), "BREPUUS");
  await chart(/Brent .*\(two\)/);
  expect(screen.queryByText(/\(one\)/)).toBeNull();
  expect(screen.queryByRole("alert")).toBeNull();
});
