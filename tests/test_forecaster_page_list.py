"""The Compare forecasters page keeps its own list of the forecasters (web/src/forecasters/forecasters.ts), so that it can
name one the published file leaves out. It must name the same series, prices and names as the registry."""

from pathlib import Path
import re
import unittest

from scripts.forecasters.registry import FORECASTERS

PAGE_LIST = Path(__file__).resolve().parents[1] / "web" / "src" / "forecasters" / "forecasters.ts"
ENTRY = re.compile(r'\{\s*series:\s*"([^"]+)",\s*price:\s*"([^"]+)",\s*name:\s*"([^"]+)"')


class ForecasterPageListTests(unittest.TestCase):
    def test_the_page_names_the_registrys_forecasters_in_its_order(self):
        page = ENTRY.findall(PAGE_LIST.read_text(encoding="utf-8"))
        self.assertEqual(page, [(f.series, f.price, f.name) for f in FORECASTERS])


if __name__ == "__main__":
    unittest.main()
