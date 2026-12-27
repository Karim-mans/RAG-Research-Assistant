import { readFileSync } from "node:fs";
import { render, screen } from "@testing-library/react";
import { vi } from "vitest";
import type { ApprovedEvent, EventsFile } from "../datedEvents";
import { EventCard } from "./EventCard";
import { EVENT_NOTES } from "./eventNotes";
import EVENTS from "./fixtures/invented-events.json";

const approved: ApprovedEvent[] = JSON.parse(readFileSync("../scripts/dated_events/reviewed.json", "utf-8")).approved;
const strait = (EVENTS as EventsFile).events.find(e => e.id === "inv-strait")!;
const note = {
  text: "An invented strait closed.", sources: [{ name: "Invented ministry", url: "https://example.org/ministry", published_on: "2026-03-02" }],
  photo: { src: "/invented.webp", alt: "A ship at sea", caption: "The invented strait in 2020.", credit: "Invented navy", url: "https://example.org/photo" },
};
const show = (changes: Partial<Parameters<typeof EventCard>[0]> = {}) => render(
  <EventCard event={strait} knownThen held focused={false} onClose={vi.fn()} left={0} top={0} width={300} notes={{ "inv-strait": note }} {...changes} />);

test("a pressed card shows the photograph with its credit, what happened, and a link to every document", () => {
  show();
  expect(screen.getByRole("img", { name: "A ship at sea" })).toHaveAttribute("src", "/invented.webp");
  expect(screen.getByText(/The invented strait in 2020/)).toHaveTextContent("Invented navy");
  expect(screen.getByRole("status")).toHaveTextContent("Invented strait closureMajor event 2 March 2026An invented strait closed.");
  expect(screen.getAllByRole("link").map(link => [link.textContent, link.getAttribute("href")])).toEqual([
    ["Invented navy", "https://example.org/photo"], ["EIA", strait.url], ["Invented ministry", "https://example.org/ministry"]]);
});

test("an event without a note shows EIA's sentence, and only a major one is given a level", () => {
  const { container } = show({ notes: {}, event: { ...strait, importance: "significant" } });
  expect(container).toHaveTextContent(`“${strait.quote}”`);
  expect(container).not.toHaveTextContent(/major|significant/i);
  expect(screen.queryByRole("img")).toBeNull();
});

test("while EIA's words may not be quoted, neither they nor a retelling of them are shown", () => {
  const { container } = show({ event: { ...strait, quote: null } });
  expect(container).not.toHaveTextContent("An invented strait closed");
  expect(screen.queryByRole("img")).toBeNull();
});

test("every note is about an approved event, and each approved event has one", () => {
  expect(Object.keys(EVENT_NOTES).sort()).toEqual(approved.map(e => e.id).sort());
});

test.each(approved.map(e => [e.label, e] as const))("the note on %s tells nothing published after EIA reported it, and fits its card", (_, event) => {
  const { text, sources } = EVENT_NOTES[event.id];
  for (const { url, published_on } of sources) {
    expect(published_on >= event.day && published_on <= event.published_on, url).toBe(true);
  }
  expect(text.length).toBeLessThanOrEqual(230);
});
