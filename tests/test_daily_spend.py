"""Ingestion's spend cap across runs (scripts/daily/spend.py): a run killed between two saves of its record still
counts what it sent, so the next run the same day cannot spend that again."""

from datetime import date
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from scripts.daily.spend import Budget, MeteredEmbeddings, MeteredResponses, price, spent_on

DAY = date(2026, 12, 20)


class Killed(BaseException):
    """What a kill looks like from inside the call: nothing after it runs, no except Exception either."""


class Words:
    """A stand-in tokenizer: one token per word."""

    @staticmethod
    def encode_ordinary(text):
        return text.split()


class KilledRunTests(unittest.TestCase):
    def setUp(self):
        self.records = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def save(self, version, budget, **record):
        (self.records / f"{version}.json").write_text(json.dumps(
            {"version": version, "day": DAY.isoformat(), "spend": budget.record(), **record}))

    def budget(self, version):
        return Budget(1.0, spent_on(self.records, DAY), journal=self.records / f"{version}.spend.jsonl",
                      day=DAY.isoformat())

    def test_a_summary_sent_by_a_run_killed_before_its_next_save_still_counts(self):
        budget = self.budget("one")
        self.save("one", budget)  # its record as last saved, before the call

        def killed(**kwargs):
            raise Killed

        client = MeteredResponses(SimpleNamespace(responses=SimpleNamespace(create=killed)), budget, Words())
        with self.assertRaises(Killed):
            client.responses.create(model="gpt-6-luna", instructions="Summarize.", input="a b c", max_output_tokens=100)
        self.assertAlmostEqual(spent_on(self.records, DAY), price("gpt-6-luna", 4, 100))

    def test_an_embedding_batch_sent_by_a_killed_run_still_counts(self):
        budget = self.budget("one")
        self.save("one", budget)
        MeteredEmbeddings(budget, "text-embedding-3-small", Words())(["a b", "c"])  # then killed while Chroma sends it
        self.assertAlmostEqual(spent_on(self.records, DAY), price("text-embedding-3-small", 3))

    def test_a_run_that_ended_counts_what_it_recorded_not_what_it_set_aside(self):
        budget = self.budget("one")
        client = MeteredResponses(SimpleNamespace(responses=SimpleNamespace(
            create=lambda **kwargs: SimpleNamespace(usage=SimpleNamespace(input_tokens=4, output_tokens=10)))),
            budget, Words())
        client.responses.create(model="gpt-6-luna", instructions="Summarize.", input="a b c", max_output_tokens=100)
        self.save("one", budget, ended_at="2026-12-20T04:00:00+00:00")
        self.assertAlmostEqual(spent_on(self.records, DAY), price("gpt-6-luna", 4, 10))

    def test_a_run_killed_before_its_first_save_still_counts(self):
        budget = self.budget("one")
        MeteredEmbeddings(budget, "text-embedding-3-small", Words())(["a b c"])
        self.assertAlmostEqual(spent_on(self.records, DAY), price("text-embedding-3-small", 3))

    def test_another_day_is_not_counted(self):
        budget = self.budget("one")
        MeteredEmbeddings(budget, "text-embedding-3-small", Words())(["a b c"])
        self.assertEqual(spent_on(self.records, date(2026, 12, 21)), 0)


if __name__ == "__main__":
    unittest.main()
