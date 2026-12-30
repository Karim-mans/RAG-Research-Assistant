"""What a night's list carries over from failed nights, and how long it may be (scripts/briefing/carried.py).

The nights are real daily runs with fake collectors, as in tests/test_briefing_what_is_new.py; the briefing's models and
its Research Assistant are fakes, so nothing is paid for."""

from datetime import date
import json
import tempfile
import unittest
from unittest.mock import patch

from scripts.briefing import carried, money, night, picking
from tests import test_daily_run
from tests.test_briefing_money import cited_run
from tests.test_briefing_night import MOVE_ID, NEW_ID, OLD_ID, Checker, Model, document, listing
from tests.test_briefing_what_is_new import Nights, article


def pick_everything(instructions, text):
    """A picking model that asks about every document it is given, up to the most it may pick."""
    documents = [entry for entry in json.loads(text)["documents"]][:picking.MAX_PICKS]
    return json.dumps({"picks": [{"development": entry["id"], "rests_on": [entry["id"]],
                                  "question": f"What happened to {entry['id']}?"} for entry in documents]})


def no_answer(question, options):
    """A run that ends properly but could not answer from the archive."""
    run = cited_run(question, options)
    run.outcome, run.cited = "insufficient_evidence", None
    return run


class CarriedNights(Nights):
    def articles(self, *slugs):
        self.collectors.articles = [article(date(2026, 12, 13), slug, f"Prices rose in region {slug}.") for slug in slugs]

    def briefing_night(self, day, ask):
        """A night with working fakes for every model but the research, which is `ask(question, options)`."""
        self.asked = []

        def research(question, **options):
            self.asked.append(question)
            return ask(question, options)

        def make(listing):
            models = night.Models("fake", pick_everything, Model(json.dumps({"items": []})), research, Checker(), Model())
            return night.make_briefing(listing, models=models, day=date(2026, 12, day), archive=self.paths.archive,
                                       store=self.paths.archive.parent / "briefings")

        return self.night(day, briefing_next=make)

    def detail(self, record):
        return test_daily_run.step(record, "briefing")["detail"]

    def titles(self, record):
        return sorted(title for title, _ in self.listed(record))


def always_down(question, options):
    raise RuntimeError("the model is down")


class RepeatedNightsTest(CarriedNights):
    def test_a_story_that_always_fails_is_listed_again_on_three_nights_then_given_up_by_name(self):
        self.night(13)
        self.articles("1")
        first = self.briefing_night(14, always_down)
        self.assertEqual((first["status"], len(self.asked)), ("partial", 1))
        for day in (15, 16, 17):
            again = self.briefing_night(day, always_down)
            self.assertEqual((self.titles(again), len(self.asked)), (["Article 1"], 1), day)
            self.assertNotIn("given_up", self.detail(again))
        after = self.briefing_night(18, always_down)
        self.assertEqual((after["status"], self.asked, self.detail(after)["state"]), ("succeeded", [], "quiet"))
        self.assertEqual(self.left_out(after), {"Article 1": "given_up"})
        [named] = self.detail(after)["given_up"]
        self.assertEqual((named["title"], named["rule"]), ("Article 1", "given_up"))
        # The quiet night counts as briefed, so the story is not even looked at again.
        self.assertNotIn("given_up", self.detail(self.briefing_night(19, always_down)))

    def test_a_new_story_has_its_own_nights_and_the_given_up_one_is_named_once(self):
        self.night(13)
        self.articles("1")
        for day in (14, 15, 16):
            self.briefing_night(day, always_down)
        self.collectors.articles.append(article(date(2026, 12, 16), "2", "Prices rose in region 2."))
        self.assertEqual(self.titles(self.briefing_night(17, always_down)), ["Article 1", "Article 2"])
        fifth = self.briefing_night(18, always_down)
        self.assertEqual(self.titles(fifth), ["Article 2"])
        self.assertEqual([each["title"] for each in self.detail(fifth)["given_up"]], ["Article 1"])
        sixth = self.briefing_night(19, always_down)
        self.assertEqual((self.titles(sixth), self.left_out(sixth)), (["Article 2"], {"Article 1": "given_up"}))
        self.assertNotIn("given_up", self.detail(sixth))

    def test_runs_of_one_date_count_as_one_night(self):
        self.night(13)
        self.articles("1")
        for _ in range(5):
            self.assertEqual(self.titles(self.briefing_night(14, always_down)), ["Article 1"])
        self.assertEqual(self.titles(self.briefing_night(15, always_down)), ["Article 1"])

    def test_a_story_answered_with_nothing_is_not_asked_again_while_the_failed_one_is(self):
        self.night(13)
        self.articles("1", "2")
        down = []

        def one_down(question, options):
            down.append(question)
            if len(down) == 1:
                raise RuntimeError("the model is down")
            return no_answer(question, options)

        self.assertEqual(self.briefing_night(14, one_down)["status"], "partial")
        record = self.briefing_night(15, no_answer)
        self.assertEqual(self.asked, [down[0]])
        [(answered, rule)] = self.left_out(record).items()
        self.assertEqual(rule, "answered_with_nothing")
        self.assertEqual([(each["title"], each["rule"]) for each in self.detail(record)["given_up"]], [(answered, rule)])
        self.assertEqual(self.detail(record)["briefing"]["state"], "nothing_researched")

    def test_five_unanswerable_stories_with_money_for_four_end_on_the_second_night(self):
        self.night(13)
        self.articles("1", "2", "3", "4", "5")
        first = self.briefing_night(14, no_answer)
        asked = set(self.asked)
        self.assertEqual(self.detail(first)["briefing"]["state"], "capped")
        self.assertLess(len(asked), 5)
        seen = [asked]
        for day in (15, 16, 17):
            record = self.briefing_night(day, no_answer)
            self.assertFalse(set(self.asked) & set().union(*seen), day)
            seen.append(set(self.asked))
        self.assertEqual(len(set().union(*seen)), 5)
        self.assertEqual(self.detail(record)["state"], "quiet")


def documents(count, day="2026-12-13", first=1, **fields):
    """Documents with an opening long enough that a few hundred do not fit picking's share."""
    return [{**document(first + n, "eia_news", f"Prices in region {first + n} " + "rose again " * 8, day), **fields}
            for n in range(count)]


class LongListTest(unittest.TestCase):
    def ids(self, entries):
        return [entry["id"] for entry in entries]

    def test_a_list_that_fits_is_left_as_it_is(self):
        short = listing(*documents(3))
        self.assertIs(carried.shortened(short, {}), short)

    def test_a_long_list_keeps_the_newest_and_the_official_first_and_records_the_rest(self):
        old, new = documents(300, "2026-12-11"), documents(100, "2026-12-13", first=1001)
        outlet = documents(100, "2026-12-13", first=2001, source_id="clew", reporting="original", opening="Prices rose.")
        long = listing(*outlet, *old, *new)
        self.assertFalse(carried.fits(long, {}))
        short = carried.shortened(long, {})
        self.assertTrue(carried.fits(short, {}))
        kept, left = self.ids(short["documents"]), short["left_out"]
        self.assertEqual({entry.pop("rule") for entry in left}, {"switched_off", "list_too_long"})
        self.assertEqual(sorted(kept + self.ids(left[1:])), sorted(self.ids(long["documents"])))
        ordered = carried.stories(long)
        self.assertEqual(ordered[2:202], self.ids(new) + self.ids(outlet))
        self.assertEqual(set(kept), set(ordered[2:len(kept) + 2]))
        # As many as fit: one more would not.
        more = carried.keep(long, ordered[:len(kept) + 3], dict.fromkeys(ordered, "list_too_long"))
        self.assertFalse(carried.fits(more, {}))

    def opened(self, count, length=2000, **fields):
        """A list of official documents that each open with `length` characters."""
        return {**listing(*documents(count, opening=("Prices rose again. " * 400)[:length], **fields)), "figures": []}

    def lengths(self, listed):
        return {len(entry.get("opening", "")) // 100 * 100 for entry in listed["documents"]}

    def test_openings_are_shortened_until_picking_could_be_paid_for_twice_before_any_story_is_left_out(self):
        for count, length in ((3, 2000), (10, 900), (20, 400), (35, 0)):
            with self.subTest(count):
                short = carried.shortened(self.opened(count), {})
                self.assertEqual((len(short["documents"]), self.lengths(short)), (count, {length}))
                self.assertTrue(carried.fits(short, {}, tries=2))
                self.assertEqual([entry["rule"] for entry in short["left_out"]], ["switched_off"])

    def test_a_long_reports_overview_is_kept_longer_than_the_other_openings(self):
        usual = self.opened(9)["documents"]
        for others, long, expected in ((3, 1, {2000, 7000}), (4, 1, {2000, 7000}), (7, 1, {900, 5400}), (0, 2, {7000}),
                                       (2, 2, {2000, 5400}), (0, 4, {1900}), (7, 4, {900})):
            with self.subTest(others=others, long=long):
                listed = {**self.opened(1), "documents": usual[:others] + self.opened(long, 7000, first=51)["documents"]}
                short = carried.shortened(listed, {})
                self.assertEqual((len(short["documents"]), self.lengths(short)), (others + long, expected))
                self.assertTrue(carried.fits(short, {}, tries=2))

    def test_a_list_that_can_be_paid_for_only_once_keeps_every_story_and_the_openings_that_fit(self):
        for count, length in ((55, 400), (120, 0)):
            with self.subTest(count):
                short = carried.shortened(self.opened(count, title="Prices in the region rose again " * 8), {})
                self.assertFalse(carried.fits(carried.opened(short, 0, 0), {}, tries=2))
                self.assertEqual((len(short["documents"]), self.lengths(short)), (count, {length}))
                self.assertTrue(carried.fits(short, {}))

    def test_stories_are_left_out_only_once_no_opening_is_left(self):
        short = carried.shortened(self.opened(500), {})
        self.assertLess(len(short["documents"]), 500)
        self.assertEqual(self.lengths(short), {0})
        self.assertTrue(carried.fits(short, {}))

    def test_an_outlets_opening_is_never_shortened_nor_one_a_summary_stands_for(self):
        outlets = documents(10, first=51, reporting="roundup", opening="Fees fell again. " * 100)
        short = carried.shortened({**self.opened(10), "documents": self.opened(10)["documents"] + outlets}, {})
        self.assertEqual([entry["opening"] for entry in short["documents"][10:]], ["Fees fell again. " * 100] * 10)
        full = self.opened(10)
        self.assertIs(carried.shortened(full, {n: "Prices rose." for n in range(1, 11)}), full)

    def test_the_picking_stage_can_pay_for_a_shortened_list(self):
        short = carried.shortened(listing(*documents(500)), {})
        model = Model(json.dumps({"picks": []}))
        with tempfile.TemporaryDirectory() as folder:
            spend = money.NightSpend(folder, short["day"])

            def paid(instructions, text):
                most = money.call_most(carried.ANSWER_MODEL, instructions, text, picking.MAX_OUTPUT_TOKENS)
                self.assertIsNone(spend.why_not("picking", most))
                return model(instructions, text)
            picking.pick(short, {}, paid)

    def test_a_value_left_out_stays_as_context_of_the_move_that_starts_from_it(self):
        full = listing()
        kept = carried.keep(full, [MOVE_ID], dict.fromkeys(carried.stories(full), "given_up"))
        self.assertEqual({figure["id"]: figure["new"] for figure in kept["figures"]},
                         {OLD_ID: False, NEW_ID: False, MOVE_ID: True})
        self.assertEqual([(each["id"], each["kind"], each["rule"]) for each in kept["left_out"][1:]],
                         [(NEW_ID, "observed", "given_up"), ("snapshot-41", "document", "given_up"),
                          ("snapshot-42", "document", "given_up")])
        none = carried.keep(full, [], dict.fromkeys(carried.stories(full), "given_up"))
        self.assertEqual((none["figures"], none["documents"], none["state"]), ([], [], "quiet"))
        self.assertIn(MOVE_ID, self.ids(none["left_out"]))

    def test_an_answered_pick_takes_with_it_what_shares_an_entry_but_not_a_roundup(self):
        roundup = {**document(43, "clew", "In brief"), "reporting": "roundup"}
        full = listing(document(41, "eia_news", "Gas"), document(42, "ofgem", "Cap"), roundup)
        accepted = [{"id": "pick-1", "rests_on": [MOVE_ID]}, {"id": "pick-2", "rests_on": [roundup["id"]]},
                    {"id": "pick-3", "rests_on": ["snapshot-41"]}, {"id": "pick-4", "rests_on": ["snapshot-42"]}]
        research = [{"pick": "pick-1", "outcome": "cited_answer", "counts": False},
                    {"pick": "pick-2", "outcome": "insufficient_evidence", "counts": False},
                    {"pick": "pick-3", "outcome": "empty_index", "counts": False},
                    {"pick": "pick-4", "outcome": "capped", "counts": False}]
        draft = {"picking": {"accepted": accepted}, "research": research}
        self.assertEqual(carried.answered_with_nothing(full, draft), {MOVE_ID, NEW_ID})

    def test_a_document_two_picks_name_is_listed_again_while_one_of_them_got_no_answer(self):
        accepted = [{"id": "pick-1", "rests_on": ["snapshot-41"]}, {"id": "pick-2", "rests_on": ["snapshot-41"]}]
        nothing = {"pick": "pick-1", "outcome": "cited_answer", "counts": False}
        full = listing(document(41, "eia_steo", "Outlook"), document(42, "ofgem", "Cap"))
        for research, spent in (([nothing, {"pick": "pick-2", "outcome": "failed", "counts": False}], set()),
                                ([nothing], set()),  # no money was left to ask the second
                                ([nothing, {**nothing, "pick": "pick-2"}], {"snapshot-41"})):
            with self.subTest(research=research):
                draft = {"picking": {"accepted": accepted}, "research": research}
                self.assertEqual(carried.answered_with_nothing(full, draft), spent)

    def test_a_list_whose_first_story_alone_does_not_fit_is_not_called_quiet(self):
        long = {**listing(*documents(2, title="x" * 200_000)), "figures": []}
        self.assertIs(carried.shortened(long, {}), long)

    def test_a_dropped_release_leaves_its_report_and_roundup_whole(self):
        release, other = documents(2)
        report = {**documents(1, first=10)[0], "reporting": "original", "reports_on": release["id"]}
        roundup = {**documents(1, first=11)[0], "reporting": "roundup",
                   "tells": [{"release": release["id"], "text": "A"}, {"release": other["id"], "text": "B"}]}
        kept = carried.keep({**listing(release, other, report, roundup), "figures": []}, [other["id"], report["id"], roundup["id"]],
                            {release["id"]: "list_too_long"})
        by_id = {entry["id"]: entry for entry in kept["documents"]}
        self.assertNotIn("reports_on", by_id[report["id"]])
        self.assertEqual(by_id[roundup["id"]]["tells"], [{"release": other["id"], "text": "B"}])

    def test_a_new_report_of_a_release_that_was_answered_with_nothing_goes_with_it(self):
        release, report = documents(2)
        report |= {"reporting": "original", "reports_on": release["id"]}
        left = carried.without_spent({**listing(release, report), "figures": []}, {release["id"]: carried.ANSWERED})
        self.assertEqual((left["documents"], left["state"]), ([], "quiet"))
        self.assertEqual({entry["rule"] for entry in left["left_out"][1:]}, {carried.ANSWERED})


class LongListNightTest(CarriedNights):
    def test_a_night_whose_list_no_longer_fits_is_shortened_and_picked_and_says_so(self):
        self.night(13)
        self.articles("1", "2", "3")
        with patch.object(carried, "fits", lambda listing, summaries, tries=1: len(listing["documents"]) <= 2):
            record = self.briefing_night(14, no_answer)
        self.assertEqual(self.detail(record)["briefing"]["state"], "nothing_researched")
        self.assertEqual((self.detail(record)["documents"], self.detail(record)["list_too_long"]), (2, 1))
        self.assertEqual(list(self.left_out(record).values()), ["list_too_long"])


if __name__ == "__main__":
    unittest.main()
