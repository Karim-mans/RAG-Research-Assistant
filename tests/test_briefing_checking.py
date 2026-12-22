"""Checking every finished sentence of a briefing night (scripts/briefing/checking.py): what is kept, repaired,
dropped, spent and recorded.

The checking and repair models are fakes (Checker and Model in test_briefing_night): a fake says "not supported" for
a sentence holding a chosen word. So these tests show only that code obeys the verdicts and catches what it can by
itself; whether a real model's verdicts are right is measured in the paid test on past days.
"""

from datetime import date
import json
import unittest

from scripts.briefing import checking, money, night
from tests.test_briefing_money import MoneyTest, Researcher, five_documents
from tests.test_briefing_night import DAY, Checker, Model, items, listing, picks, repair


def one_item(*texts):
    return items(("pick-1", [(text, ["claim-1-1"]) for text in texts]))


class CheckingTest(unittest.TestCase):
    setUp = MoneyTest.setUp
    run_night, draft, record, prefill = MoneyTest.run_night, MoneyTest.draft, MoneyTest.record, MoneyTest.prefill

    def night_of(self, statement, written, check=None, fix=None, version="daily-20261214T033000Z", day=DAY):
        """A night with one pick whose one claim states `statement`, written as `written`."""
        return self.run_night(Model(picks(["snapshot-41"])), Model(one_item(*written)), Researcher(statement=statement),
                              listed=listing(version=version, day=day), check=check, fix=fix)

    def checked(self):
        [item] = self.draft()["checking"]["items"]
        return item

    def test_a_changed_number_is_caught_by_code_without_a_model_call_and_dropped(self):
        detail = self.night_of("Storage fell by 80 Bcf.", ["Storage fell by 95 Bcf."],
                               fix=Model(repair("Storage fell by 90 Bcf.")))
        self.assertEqual((detail["state"], detail["items"], detail["dropped"]), ("all_dropped", 0, 1))
        self.assertEqual(self.check.calls, [])  # neither version reached the model
        self.assertEqual(len(self.repair.calls), 1)  # repaired once, never twice
        item = self.checked()
        self.assertEqual([v["sentences"][0]["code"] for v in item["versions"]],
                         [["the number 95 is not in the claims or figures it names"],
                          ["the number 90 is not in the claims or figures it names"]])
        self.assertEqual(item["outcome"], "dropped")
        [dropped] = self.draft()["checking"]["dropped"]
        self.assertEqual(dropped["sentences"], ["Storage fell by 90 Bcf."])
        self.assertIn("failed its check again after one repair", dropped["reason"])
        self.assertEqual(self.draft()["items"], [])  # no new draft items: the last briefing stays

    def test_what_code_cannot_see_is_dropped_on_the_models_verdict(self):
        cases = {  # name: (what the claim says, what the writer wrote, its repair, the word the fake checker flags)
            "swapped direction": ("Storage fell by 80 Bcf.", "Storage rose by 80 Bcf.", "Storage rose sharply by 80 Bcf.",
                                  "rose"),
            "slower growth as a fall": ("Demand grew by 1%, more slowly than a year before.", "Demand fell by 1%.",
                                        "Demand fell by 1% from a year before.", "fell"),
            "invented cause": ("Storage fell by 80 Bcf.", "Storage fell by 80 Bcf because of cold weather.",
                               "Storage fell by 80 Bcf because it was cold.", "because"),
            "forecast as fact": ("EIA expects prices to fall by 5% in 2027.", "Prices fell by 5% in 2027.",
                                 "Prices fell by 5% in 2027, EIA said.", "fell"),
        }
        for n, (name, (statement, written, repaired, word)) in enumerate(cases.items()):
            with self.subTest(name):
                check = Checker(**{word: f"the claims do not support it ({name})"})
                detail = self.night_of(statement, [written], check=check, fix=Model(repair(repaired)),
                                       version=f"daily-{name.replace(' ', '-')}", day=date(2026, 12, 1 + n))
                self.assertEqual((detail["state"], detail["items"]), ("all_dropped", 0))
                item = self.checked()
                self.assertEqual([v["sentences"][0]["code"] for v in item["versions"]], [[], []])  # code passed both
                self.assertEqual([v["sentences"][0]["verdict"]["verdict"] for v in item["versions"]],
                                 ["not_supported", "not_supported"])
                self.assertEqual((len(check.calls), len(self.repair.calls)), (2, 1))
                self.assertIn(name, self.draft()["checking"]["dropped"][0]["reason"])

    def test_a_repair_that_fixes_the_item_keeps_it(self):
        detail = self.night_of("Storage fell by 80 Bcf.", ["Storage rose by 80 Bcf."],
                               check=Checker(rose="the claim says storage fell"),
                               fix=Model(repair("Storage fell by 80 Bcf.")))
        self.assertEqual((detail["state"], detail["items"], detail["dropped"]), ("drafted", 1, 0))
        self.assertEqual([s["text"] for s in self.draft()["items"][0]["sentences"]], ["Storage fell by 80 Bcf."])
        item = self.checked()
        self.assertEqual(item["outcome"], "repaired")
        # Every version of the sentence is kept, with the claims it names and its verdict.
        self.assertEqual([(v["version"], v["sentences"][0]["text"], v["sentences"][0]["verdict"]["verdict"])
                          for v in item["versions"]],
                         [("written", "Storage rose by 80 Bcf.", "not_supported"),
                          ("repaired", "Storage fell by 80 Bcf.", "supported")])
        self.assertEqual(item["versions"][0]["sentences"][0]["claims"], {"claim-1-1": "Storage fell by 80 Bcf."})
        # The repair saw the item, its claims and the reasons it failed, and nothing from the night's list.
        sent = json.loads(self.repair.calls[0]["input"])
        self.assertEqual(set(sent), {"sentences", "claims", "figures", "failed_because"})
        self.assertEqual(sent["failed_because"], ["sentence 1: not supported: the claim says storage fell"])
        self.assertEqual(item["repair"]["raw_answer"], json.dumps(repair("Storage fell by 80 Bcf.")))

    def test_a_repair_that_names_a_claim_it_was_not_given_cannot_save_the_item(self):
        bad = {"sentences": [{"text": "Storage fell by 80 Bcf.", "rests_on": ["claim-9-9"]}]}
        detail = self.night_of("Storage fell by 80 Bcf.", ["Storage fell by 95 Bcf."], fix=Model(bad))
        self.assertEqual(detail["state"], "all_dropped")
        item = self.checked()
        self.assertEqual(item["repair"]["rejected"][0]["reason"], "names claim-9-9, which it was not given")
        self.assertIn("the repair left no sentence", item["reason"])

    def test_a_check_answer_that_cannot_be_read_keeps_nothing(self):
        detail = self.night_of("Storage fell by 80 Bcf.", ["Storage fell by 80 Bcf."], check=Model("Looks fine.", "OK"),
                               fix=Model(repair("Storage fell by 80 Bcf in all.")))
        self.assertEqual(detail["state"], "all_dropped")
        self.assertIn("could not be read", self.checked()["reason"])

    def test_fewer_than_three_items_are_fine(self):
        detail = self.run_night(Model(picks(["snapshot-41"], ["snapshot-42"])),
                                Model(items(("pick-1", [("Storage fell by 80 Bcf.", ["claim-1-1"])]),
                                            ("pick-2", [("Storage fell by 95 Bcf.", ["claim-2-1"])]))),
                                Researcher(), listed=five_documents(), fix=Model(repair("Storage fell by 95 Bcf.")))
        self.assertEqual((detail["state"], detail["items"], detail["dropped"]), ("drafted", 1, 1))
        self.assertEqual([item["pick"] for item in self.draft()["items"]], ["pick-1"])

    def test_checking_money_running_out_drops_the_unchecked_items(self):
        self.prefill([{"stage": "checking", "for": "checking", "key": "earlier", "most": 0.0199, "cost": 0.0199}])
        detail = self.night_of("Storage fell by 80 Bcf.", ["Storage fell by 80 Bcf."])
        self.assertEqual((detail["state"], detail["items"]), ("all_dropped", 0))
        self.assertEqual(self.check.calls, [])
        reason = self.draft()["checking"]["dropped"][0]["reason"]
        self.assertTrue(reason.startswith("unchecked: "), reason)
        self.assertIn("checking's $0.02 share", reason)
        self.assertLessEqual(self.spend.spent("checking"), money.SHARES["checking"])

    def test_checks_and_repairs_spend_only_from_checkings_share(self):
        self.night_of("Storage fell by 80 Bcf.", ["Storage rose by 80 Bcf."], check=Checker(rose="it fell"),
                      fix=Model(repair("Storage fell by 80 Bcf.")))
        steps = [step["stage"] for step in self.record()["steps"]]
        self.assertEqual(steps, ["picking", "research", "writing", "checking", "checking", "checking"])
        self.assertLessEqual(self.spend.spent("checking"), money.SHARES["checking"])

    def test_without_a_checking_model_nothing_is_kept(self):
        self.listed = listing()
        self.spend = money.NightSpend(self.store, self.listed["day"])
        models = night.Models("fake", Model(picks(["snapshot-41"])), Model(one_item("Storage fell by 80 Bcf.")),
                              Researcher(spend=self.spend))
        detail = night.make_briefing(self.listed, archive=self.archive, store=self.store, models=models,
                                     day=DAY, index=self.index, spend=self.spend)
        self.assertEqual((detail["state"], detail["items"]), ("all_dropped", 0))
        self.assertEqual(self.draft()["checking"]["dropped"][0]["reason"],
                         "unchecked: no checking model is switched on")

    def test_text_sent_to_the_checker_is_screened(self):
        detail = self.night_of("Storage fell by 80 Bcf, said press@example.org.", ["Storage fell by 80 Bcf."])
        self.assertEqual(detail["state"], "drafted")
        [call] = self.check.calls
        self.assertNotIn("press@example.org", call["input"])
        self.assertIn("[EMAIL]", call["input"])

    def test_the_record_says_the_checker_is_the_writers_model_and_is_measured_in_the_paid_test(self):
        self.night_of("Storage fell by 80 Bcf.", ["Storage fell by 80 Bcf."])
        record = self.draft()["checking"]
        self.assertEqual((record["checker"]["model"], record["checker"]["same_model_as_writer"]), ("fake", True))
        self.assertIn("same model", record["checker"]["note"])
        self.assertIn("measured in the paid test", record["checker"]["note"])
        self.assertEqual(record["prompts"], checking.PROMPT_VERSIONS)
        self.assertIn("untrusted data", self.check.calls[0]["instructions"])


class CodeCheckTest(unittest.TestCase):
    """The code check on its own: what it catches and what it lets through to the model."""

    SUPPORT = checking.plain("Working gas in U.S. storage fell by 80 Bcf in the week ending December 12, EIA said. "
                             "Henry Hub: 3.98 $/MMBTU (2026-11-28)")

    def problems(self, text):
        return checking.code_problems(text, self.SUPPORT)

    def test_numbers_units_dates_places_and_names_must_be_in_the_support(self):
        self.assertEqual(self.problems("EIA said US storage fell by 80 Bcf in the week to December 12."), [])
        self.assertEqual(self.problems("Henry Hub was $3.98 in Nov. 2026."), [])  # a month from an ISO date
        self.assertEqual(self.problems("Storage fell by 8 million Bcf in Texas on Monday in January."),
                         ["the number 8 is not in the claims or figures it names",
                          "the unit million is not in the claims or figures it names",
                          "the date January is not in the claims or figures it names",
                          "the name Texas is not in the claims or figures it names",
                          "the day Monday is not in the claims or figures it names"])
        self.assertEqual(self.problems("Ofgem said storage fell by 80 per cent."),
                         ["the unit % is not in the claims or figures it names",
                          "the name Ofgem is not in the claims or figures it names"])

    def test_a_figure_only_in_a_quoted_documents_title_is_not_support(self):
        claim = {"statement": "Storage fell by 80 Bcf.", "citations": [],
                 "sources": [{"title": "Storage fell 95 Bcf in Texas"}]}
        support = checking.support_text(["claim-1-1"], {"claim-1-1": claim})
        self.assertEqual(checking.code_problems("Storage fell by 95 Bcf in Texas.", support),
                         ["the number 95 is not in the claims or figures it names",
                          "the name Texas is not in the claims or figures it names"])

    def test_a_month_is_its_name_not_a_word_that_starts_like_it(self):
        support = checking.plain("Output declined 5% in the market, which may fall in July, EIA said.")
        for text in ("Output declined 5% in December.", "Output declined 5% in March.", "EIA said in May."):
            with self.subTest(text):
                self.assertEqual(checking.code_problems(text, support)[-1:],
                                 [f"the date {text.split()[-1].rstrip('.')} is not in the claims or figures it names"])
        self.assertEqual(checking.code_problems("Junior output declined 5% in Jul.", support),
                         ["the name Junior is not in the claims or figures it names"])  # a name, not June

    def test_a_number_inside_another_does_not_count(self):
        self.assertEqual(self.problems("Henry Hub was $3.9."),
                         ["the number 3.9 is not in the claims or figures it names"])

    def test_direction_cause_and_forecasts_pass_code_and_are_left_to_the_model(self):
        self.assertEqual(self.problems("Storage rose by 80 Bcf because of cold weather."), [])


if __name__ == "__main__":
    unittest.main()
