import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { AnswerView } from "./AnswerView";
import type { Answer, Citation } from "./types";

function reply(status: number, body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }));
}

const citation: Citation = {
  ref: "P1.1",
  quote: "rose 5 percent",
  title: "Storage report",
  date: "2026-02-01",
  url: "https://www.eia.gov/todayinenergy/detail.php?id=1",
  publisher: "EIA, Today in Energy",
};

function answerCiting(quote: string): Answer {
  return {
    run_id: "run-cited",
    question: "How did US gas stocks change?", title: "How did US gas stocks change?", follow_up_to: null,
    kind: "answer",
    claims: [{ statement: "Stocks rose 5%.", citations: [{ ...citation, quote }] }],
    gap: null,
    message: null,
  };
}

function passage(text: string, table?: string[]) {
  return { text, title: citation.title, date: citation.date, url: citation.url,
           publisher: citation.publisher, ...(table ? { table } : {}) };
}

/** Open the answer's one citation, its passage answering with `text` (and its whole `table`); the viewer dialog. */
async function open(quote: string, text: string, table?: string[]) {
  const fetch = vi.fn().mockReturnValue(reply(200, passage(text, table)));
  vi.stubGlobal("fetch", fetch);
  render(<AnswerView askId="ask-1" answer={answerCiting(quote)} />);
  await userEvent.click(screen.getByRole("button", { name: "Show in passage" }));
  return { fetch, viewer: await screen.findByRole("dialog", { name: "Cited passage" }) };
}

afterEach(() => vi.unstubAllGlobals());

test("clicking a citation shows its passage with the quote highlighted, and where it comes from", async () => {
  const { fetch, viewer } = await open("rose 5 percent", "Stocks were low in January. Stocks rose 5 percent in February.");
  expect(fetch).toHaveBeenCalledWith("/api/runs/ask-1/citations/P1.1");
  expect(within(viewer).getByText("rose 5 percent", { selector: "mark" })).toBeInTheDocument();
  expect(viewer).toHaveTextContent("Stocks were low in January. Stocks rose 5 percent in February.");
  expect(viewer).toHaveTextContent("EIA, Today in Energy");
  expect(within(viewer).getByRole("link", { name: /Storage report/ })).toHaveAttribute("href", citation.url);
});

test("the highlight finds a quote across line breaks, extra spaces and typographic quotes and dashes", async () => {
  // The model quotes plain text; the saved passage keeps the page's layout and typography.
  const text = "The Administration , declined.\nIt said “prices\n  rose”—sharply, in the five\x02year average.";
  const { viewer } = await open('Administration, declined. It said "prices rose"-sharply, in the five-year', text);
  const mark = viewer.querySelector("mark")!;
  expect(mark.textContent).toBe("Administration , declined.\nIt said “prices\n  rose”—sharply, in the five\x02year");
  expect(viewer.querySelector(".passage")!.textContent).toBe(text);
});

test("the highlight finds a quote across page markers, spaces beside a dash and a changed first letter", async () => {
  const text = "PDF p. 6 · less supply. We\n\nPDF p. 6 · forecast that the UAE —shut in output (2019- 2024) after\n\nPDF p. 6 · June.";
  const { viewer } = await open("we forecast that the UAE—shut in output (2019–2024) after June.", text);
  expect(viewer.querySelector("mark")!.textContent)
    .toBe("We\n\nPDF p. 6 · forecast that the UAE —shut in output (2019- 2024) after\n\nPDF p. 6 · June");
  expect(viewer.querySelector(".passage")!.textContent).toBe(text);
});

test.each([
  ["Rates were 3.0-1.2", "Rates were 3.0 -1.2 in May."],
  ["-2.5 points", "Rates were 4 - 2.5 points in May."],
  ["-$2.5 billion", "Costs were 4 - $2.5 billion in May."],
  ["Energy......... 80.075 3.2", "All items less food and energy......... 80.075 3.2"],
  ["Energy | 60.805 | 3.0", "Services less energy | 60.805 | 3.0"],
  ["Energy 60.805 3.0", "Services less energy 60.805 3.0"],
  ["Energy 3.0", "All items less food and energy 3.0"],
  ["Crude oil spot price (dollars per barrel) $69 $97 $86", "Brent crude oil spot price (dollars per barrel) $69 $97 $86"],
  ["-US$3 billion", "Costs were 4 - US$3 billion in May."],
  ["-¥7 billion", "Costs were 4 - ¥7 billion in May."],
])(
  "the highlight never reads a minus sign as a dash, or a row's label as the end of another's: %s", async (quote, text) => {
    const { viewer } = await open(quote, text);
    expect(viewer.querySelector("mark")).toBeNull();
  });

test("a quote that is not found shows the passage unhighlighted", async () => {
  const { viewer } = await open("fell 9 percent", "Stocks rose 5 percent in February.");
  expect(viewer).toHaveTextContent("Stocks rose 5 percent in February.");
  expect(viewer.querySelector("mark")).toBeNull();
});

test("a passage that cannot be shown says so and keeps the link to the original", async () => {
  vi.stubGlobal("fetch", vi.fn().mockReturnValue(reply(404, { status: "not_found", message: "This passage cannot be shown." })));
  render(<AnswerView askId="ask-1" answer={answerCiting("rose 5 percent")} />);
  await userEvent.click(screen.getByRole("button", { name: "Show in passage" }));
  const viewer = await screen.findByRole("dialog", { name: "Cited passage" });
  expect(await within(viewer).findByText(/cannot be shown here/)).toBeInTheDocument();
  expect(within(viewer).getByRole("link", { name: /Storage report/ })).toHaveAttribute("href", citation.url);
});

test("the viewer closes with its button and with Escape, and shows no passage ref", async () => {
  const { viewer } = await open("rose 5 percent", "Stocks rose 5 percent.");
  expect(viewer).not.toHaveTextContent("P1.1");
  await userEvent.click(within(viewer).getByRole("button", { name: "Close" }));
  expect(screen.queryByRole("dialog")).toBeNull();
  await userEvent.click(screen.getByRole("button", { name: "Show in passage" }));
  await screen.findByRole("dialog", { name: "Cited passage" });
  await userEvent.keyboard("{Escape}");
  expect(screen.queryByRole("dialog")).toBeNull();
});

test("the highlight leaves out a full stop the model added where the passage's sentence goes on", async () => {
  const { viewer } = await open("rose 2.5%.", "Prices rose 2.5% in March.");
  expect(viewer.querySelector("mark")!.textContent).toBe("rose 2.5%");
});

test("the highlight never ends inside a number or an abbreviation, as the check would not", async () => {
  // "rose 2" first appears inside "rose 2.5", "5%" inside "0.5%" and "the U" inside "the U.S.": each is matched later.
  const { viewer } = await open("rose 2", "Gas rose 2.5% and oil rose 2 points.");
  expect(viewer.querySelector("mark")!.parentElement!.textContent).toBe("Gas rose 2.5% and oil rose 2 points.");
  expect(viewer.querySelector("mark")!.previousSibling!.textContent).toBe("Gas rose 2.5% and oil ");
});

test("a quote matched only inside a number or an abbreviation shows the passage unhighlighted", async () => {
  const { viewer } = await open("5% in March", "Prices rose 0.5% in March.");
  expect(viewer.querySelector("mark")).toBeNull();
});

test("closing the viewer returns focus to the citation's button", async () => {
  await open("rose 5 percent", "Stocks rose 5 percent.");
  await userEvent.keyboard("{Escape}");
  expect(screen.getByRole("button", { name: "Show in passage" })).toHaveFocus();
});

test("Tab stays inside the viewer, in both directions", async () => {
  const { viewer } = await open("rose 5 percent", "Stocks rose 5 percent.");
  const [close, source] = [within(viewer).getByRole("button", { name: "Close" }), within(viewer).getByRole("link", { name: /Storage report/ })];
  expect(close).toHaveFocus();
  for (const [shift, reached] of [[false, source], [false, close], [true, source], [true, close]] as const) {
    await userEvent.tab({ shift });
    expect(reached).toHaveFocus();
  }
  // From the passage's own text, where a click leaves no control focused.
  close.blur();
  await userEvent.tab();
  expect(close).toHaveFocus();
});

const TABLE = ["Month / Price | Change", "January / 3.52 | Change / -2%", "February / 3.61 | Change / 3%"];

test("a cited table row is shown inside its whole table with the row marked", async () => {
  const { viewer } = await open("January / 3.52", "January / 3.52 | Change / -2%", TABLE);
  const rows = within(viewer).getAllByRole("row");
  expect(rows.map((row) => row.textContent)).toEqual(TABLE);
  expect(rows.map((row) => row.getAttribute("aria-current"))).toEqual([null, "true", null]);
  expect(within(rows[1]).getByText("January / 3.52", { selector: "mark" })).toBeInTheDocument();
});

test("a table quote that skips cells of its row still marks that row", async () => {
  const { viewer } = await open("February | 3%", "February / 3.61 | Change / 3%", TABLE);
  const rows = within(viewer).getAllByRole("row");
  expect(rows.map((row) => row.getAttribute("aria-current"))).toEqual([null, null, "true"]);
});

test("a table whose cited row cannot be found is shown with no row marked", async () => {
  const { viewer } = await open("March / 3.70", "January / 3.52 | Change / -2%", TABLE);
  expect(within(viewer).getAllByRole("row").map((row) => row.getAttribute("aria-current"))).toEqual([null, null, null]);
});

test("a quote found in several rows marks the cited passage's own row", async () => {
  const rows = ["Year / 2025 | Price / 3.52", "Year / 2026 | Price / 3.52"];
  const { viewer } = await open("3.52", "Year / 2026 | Price / 3.52", rows);
  expect(within(viewer).getAllByRole("row").map((row) => row.getAttribute("aria-current"))).toEqual([null, "true"]);
});
