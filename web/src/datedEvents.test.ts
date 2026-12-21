import { expect, test } from "vitest";
import { type ApprovedEvent, eventsAt } from "./datedEvents";

const event = (id: string, changes: Partial<ApprovedEvent> = {}): ApprovedEvent => ({
  id, label: id, importance: "significant", day: "2026-03-02", year_stated: true, commodities: ["BREPUUS"],
  quote: "The price increase followed Iran’s closure of the Strait of Hormuz on March 2.", title: "Article 7",
  url: "https://www.eia.gov/todayinenergy/detail.php?id=7", published_on: "2026-03-26", availability: "estimated",
  available_on: "2026-03-26", publisher: "EIA", passage_ref: "P7.2", collected_on: "2026-11-19", reasons: [],
  ...changes,
});
const shown = (...args: Parameters<typeof eventsAt>) => eventsAt(...args).map(({ event, knownThen }) => (knownThen ? event.id : `${event.id}, not known then`));

const levels = [event("war", { importance: "major" }), event("quota"), event("upkeep", { importance: "context" })];

test("the selector shows major and significant events unless asked for fewer or for all", () => {
  expect(shown(levels, { asOf: "2026-04-07" })).toEqual(["war", "quota"]);
  expect(shown(levels, { asOf: "2026-04-07", visibility: "major" })).toEqual(["war"]);
  expect(shown(levels, { asOf: "2026-04-07", visibility: "all" })).toEqual(["war", "quota", "upkeep"]);
});

test("an event stays out until its document was published, whatever its level and however long ago it happened", () => {
  const war = [event("war", { importance: "major" })];
  expect(shown(war, { asOf: "2026-03-25", visibility: "all" })).toEqual([]);
  expect(shown(war, { asOf: "2026-03-26", visibility: "all" })).toEqual(["war"]);
});

test("looking back adds later events, marked, and the selector still applies", () => {
  expect(shown(levels, { asOf: "2026-03-10", lookingBack: true })).toEqual(["war, not known then", "quota, not known then"]);
  expect(shown(levels, { asOf: "2026-04-07", lookingBack: true, visibility: "all" })).toEqual(["war", "quota", "upkeep"]);
});

test("an event of unknown availability is never shown as known at the time", () => {
  const edited = [event("edited", { importance: "major", availability: "unknown" })];
  expect(shown(edited, { asOf: "2026-12-01", visibility: "all" })).toEqual([]);
  expect(shown(edited, { asOf: "2026-12-01", visibility: "all", lookingBack: true })).toEqual(["edited, not known then"]);
});

test("a sentence only in an edited copy counts from the day that copy was first seen, not the date it carries", () => {
  const edited = [event("edited", { available_on: "2026-11-19" })];
  expect(shown(edited, { asOf: "2026-04-07" })).toEqual([]);
  expect(shown(edited, { asOf: "2026-04-07", lookingBack: true })).toEqual(["edited, not known then"]);
  expect(shown(edited, { asOf: "2026-11-19" })).toEqual(["edited"]);
});
