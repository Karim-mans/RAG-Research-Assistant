"""The check of forecasters.json: the page's sample passes, and each kind of fault is refused by name."""

from copy import deepcopy
import json
import unittest

from scripts.forecasters.file_format import problems
from scripts.forecasts.file_format import dump
from tests.forecaster_sample import PATH, sample


class ForecasterFormatTests(unittest.TestCase):
    def setUp(self):
        self.file = sample()

    def test_the_pages_sample_is_the_one_written_here_and_passes(self):
        self.assertEqual(PATH.read_text(encoding="utf-8"), dump(self.file))
        self.assertEqual(problems(json.loads(PATH.read_text(encoding="utf-8"))), [])

    def test_a_forecaster_or_the_real_price_may_be_missing(self):
        brent = self.file["prices"][0]
        brent["real"] = None
        del brent["forecasters"][0]
        self.assertEqual(problems(self.file), [])

    def refuses(self, message, change):
        file = deepcopy(self.file)
        change(file, {f["series_id"]: f for price in file["prices"] for f in price["forecasters"]})
        found = problems(file)
        self.assertTrue(any(message in problem for problem in found), found)

    def test_each_fault_is_named(self):
        bank = ("WB_BRENT", 3)  # October 2026: 2026, 2027 and 2028
        for message, change in {
            "expected 'forecaster-figures/1'": lambda file, _: file.update(format="forecaster-figures/0"),
            "not the registry's, in its order": lambda file, _: file["prices"].reverse(),
            "each once and in its order": lambda file, _: file["prices"][0]["forecasters"].reverse(),
            "WB_BRENT.counted": lambda _, by: by["WB_BRENT"].update(counted=False),
            "IMF_WEO_OIL.note": lambda _, by: by["IMF_WEO_OIL"].update(note=None),
            "editions are repeated or out of order": lambda _, by: by["WB_BRENT"]["editions"].reverse(),
            "years are out of order": lambda _, by: by[bank[0]]["editions"][bank[1]]["figures"].reverse(),
            "from after the year was over": lambda _, by: by[bank[0]]["editions"][bank[1]]["figures"][0].update(year="2025"),
            "no plausible price": lambda _, by: by[bank[0]]["editions"][bank[1]]["figures"][0].update(value=9.1),
            "first copy counts from": lambda _, by: by[bank[0]]["editions"][bank[1]]["figures"][0].update(available_from="2026-10-27"),
            "not marked as corrected": lambda _, by: by[bank[0]]["editions"][bank[1]]["figures"][1].update(year="2026"),
            "is no day": lambda _, by: by[bank[0]]["editions"][bank[1]].update(published_on="2026-02-31"),
            "recorded_months is EIA's alone": lambda _, by: by["BREPUUS"]["editions"][0]["figures"][0].update(recorded_months=12),
            "contributors is the ECB survey's alone": lambda _, by: by["ECB_SPF_BRENT"]["editions"][0]["figures"][0].pop("contributors"),
            "published before the year was over": lambda file, _: file["prices"][0]["real"]["years"][1].update(published_on="2026-12-08"),
            "unexpected summary": lambda file, _: file.update(summary={}),
            "is not a number": lambda _, by: by[bank[0]]["editions"][bank[1]]["figures"][0].update(value=float("nan")),
        }.items():
            with self.subTest(message):
                self.refuses(message, change)


if __name__ == "__main__":
    unittest.main()
