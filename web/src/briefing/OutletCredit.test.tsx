import { render, screen } from "@testing-library/react";
import { BriefingItems } from "./BriefingItems";
import type { Briefing, DocumentCopy } from "./briefing";

/** A briefing of one item quoting one document. */
function show(copy: Partial<DocumentCopy>) {
  const briefing: Briefing = {
    format: "briefing/1", date: "2026-10-09", cutoff: "2026-10-09T03:30:00Z", published_at: "2026-10-09T04:00:00Z", version: 1,
    history: [], documents: { "snapshot-1": { publisher: "Clean Energy Wire", title: "In brief", url: "https://example.org/1",
      published_on: "2026-10-09", ...copy } },
    items: [{ id: "item-1", day: "2026-10-09", topics: ["gas"], region: "global", figures: {},
      sentences: [{ text: "Storage was low.", rests_on: ["claim-1-1"] }],
      claims: { "claim-1-1": { statement: "Storage was low.", citations: [{ quote: "a record low", title: null, date: null,
        url: null, locator: null, document: "snapshot-1", figure: null }] } } }],
  };
  render(<BriefingItems briefing={briefing} items={briefing.items} open followUp={false} />);
}

test("a quote from a roundup says it is second-hand and gives its authors and licence", () => {
  show({ reporting: "roundup", byline: "Ada Writer", licence: "CC BY 4.0", licence_url: "https://creativecommons.org/licenses/by/4.0/" });
  expect(screen.getByText(/second-hand, from other outlets’ reports\. By Ada Writer\./)).toBeInTheDocument();
  expect(screen.getByRole("link", { name: "CC BY 4.0" })).toHaveAttribute("href", "https://creativecommons.org/licenses/by/4.0/");
});

test("a report passed on from another outlet names that outlet", () => {
  show({ reporting: "relayed", credits: ["Handelsblatt"], licence: "CC BY 4.0" });
  expect(screen.getByText(/second-hand: first reported by Handelsblatt\./)).toBeInTheDocument();
  show({ reporting: "original", credits: ["Die Zeit"], licence: "CC BY 4.0" });
  expect(screen.getByText(/not an official source\. It also credits Die Zeit\./)).toBeInTheDocument();
});

test("an outlet's own report is not called a roundup, and an official document has no such line", () => {
  show({ reporting: "original", licence: "CC BY 4.0" });
  expect(screen.getByText(/News report, not an official source\./)).toBeInTheDocument();
  show({ title: "Official release" });
  expect(screen.getAllByText(/licensed under/)).toHaveLength(1);
});
