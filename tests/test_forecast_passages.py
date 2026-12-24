"""Report passages for each outlook edition and series, found by a search limited to that edition's report."""

from contextlib import closing, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from scripts.forecasts.__main__ import main, spend
from scripts.forecasts.file_format import check_files
from scripts.forecasts.passages import (SELECTION, Selection, edition_passages, edition_reports, estimate, find_passages,
                                       report_links, report_texts, ReportSearch, to_search)
from scripts.forecasts.series import ECONOMY, SERIES, TRACKED
from scripts.retrieval.corpus import Passage, open_corpus, save_corpus
from scripts.retrieval.keyword import open_keyword_index
from scripts.retrieval.refs import passage_ref
from tests.offline_search import PretendReranker, tiny_index
from tests import test_forecast_files

HENRY_HUB, WTI, STORAGE = (next(s for s in SERIES if s.code == code) for code in ("NGHHUUS", "WTIPUUS", "NGWGPUS"))


def page(snapshot, month, page_number, body, *, kind="pdf_text", url=None):
    """One passage of an outlook document that reports on `month`."""
    url = url or f"https://www.eia.gov/outlooks/steo/archives/{month}.pdf"
    section = f"page-{page_number}" if kind == "pdf_text" else f"page-{page_number}-table-1"
    return Passage(f"file:eia_steo:{url}:{snapshot}:h{snapshot}:{section}.1", f"{url}\n\n{body}",
                   {"source_id": "eia_steo", "snapshot_id": snapshot, "title": url.rsplit("/", 1)[1],
                    "canonical_url": url, "published_on": f"{month}-10", "reference_period": month,
                    "evidence_type": kind, "locator": f"PDF p. {page_number}", "section": f"page-{page_number}"})


def workbook_row(snapshot, month, row, body):
    url = f"https://www.eia.gov/outlooks/steo/archives/{month}_base.xlsx"
    return Passage(f"file:eia_steo:{url}:{snapshot}:w{snapshot}:{row}", f"{url}\n\n{body}",
                   {"source_id": "eia_steo", "snapshot_id": snapshot, "title": url.rsplit("/", 1)[1],
                    "canonical_url": url, "published_on": f"{month}-10", "reference_period": month,
                    "evidence_type": "workbook", "locator": f"2tab row {row}"})


def two_editions():
    """January's report (two pages) and workbook, and February's report."""
    return [page(10, "2026-01", 3, "We expect the Henry Hub price to average $4 this winter."),
            page(10, "2026-01", 4, "Cold weather raised storage withdrawals."),
            workbook_row(11, "2026-01", 7, "NGHHUUS Henry Hub 3.9 4.1"),
            page(20, "2026-02", 2, "Henry Hub prices fell as storage stayed high.")]


class FakeSearch:
    """Answers each search with the catalog's passages of the snapshots it is limited to, as citation records, and
    records the calls. `answer` replaces what a call returns, to test results the finder must refuse."""

    def __init__(self, catalog, answer=None):
        self.catalog, self.answer, self.calls = catalog, answer, []
        self.usage = {"searches": 0, "reranked": 0, "search_units": 0, "unreported_units": 0}

    def __call__(self, series, snapshots):
        self.calls.append((series.code, tuple(snapshots)))
        if self.answer is not None:
            return self.answer
        return {passage_ref(key): {**json.loads(meta), "reference_period": month, "text": text}
                for key, text, snapshot, meta, month in self.catalog.execute(
                    "SELECT id, text, p.snapshot_id, metadata, reference_period FROM passages p "
                    "JOIN releases USING (snapshot_id) ORDER BY position") if snapshot in snapshots}


class FinderTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def catalog(self, passages):
        path = self.root / f"catalog{len(list(self.root.iterdir()))}.passages.sqlite3"
        save_corpus(path, passages)
        return self.enterContext(closing(open_corpus(path)))

    def test_each_edition_and_series_gets_passages_from_that_editions_report_alone(self):
        catalog = self.catalog(two_editions())
        search = FakeSearch(catalog)
        cache = find_passages({}, edition_reports(catalog, ["2026-01", "2026-02"]), search, series=[HENRY_HUB])
        # The search is limited to the edition's report, never its workbook or another edition.
        self.assertEqual([snapshots for _, snapshots in search.calls], [(10,), (20,)])
        found = edition_passages(cache)
        # Page 4 is about storage, not the Henry Hub price, so it is not kept however the search ranked it.
        self.assertEqual(found["2026-01", HENRY_HUB.code], [
            {"ref": "P10.page-3.1", "locator": "PDF p. 3", "url": "https://www.eia.gov/outlooks/steo/archives/2026-01.pdf"}])
        self.assertEqual([p["ref"] for p in found["2026-02", HENRY_HUB.code]], ["P20.page-2.1"])
        # Each edition also links to its report, whether or not a passage was found in it.
        self.assertEqual(report_links(cache), {"2026-01": "https://www.eia.gov/outlooks/steo/archives/2026-01.pdf",
                                               "2026-02": "https://www.eia.gov/outlooks/steo/archives/2026-02.pdf"})

    def test_a_rerun_with_unchanged_inputs_makes_no_search(self):
        catalog = self.catalog(two_editions())
        cache = find_passages({}, edition_reports(catalog, ["2026-01", "2026-02"]), FakeSearch(catalog))
        again = FakeSearch(catalog)
        self.assertEqual(find_passages(cache, edition_reports(catalog, ["2026-01", "2026-02"]), again), cache)
        self.assertEqual(again.calls, [])

    def test_a_changed_report_searches_that_edition_again_and_no_other(self):
        before = self.catalog(two_editions())
        cache = find_passages({}, edition_reports(before, ["2026-01", "2026-02"]), FakeSearch(before), series=[HENRY_HUB])
        changed = two_editions()
        changed[3] = page(20, "2026-02", 2, "Henry Hub prices fell as storage stayed well above average.")
        after = self.catalog(changed)
        search = FakeSearch(after)
        find_passages(cache, edition_reports(after, ["2026-01", "2026-02"]), search, series=[HENRY_HUB])
        self.assertEqual(search.calls, [(HENRY_HUB.code, (20,))])

    def test_changed_search_settings_search_every_edition_again(self):
        catalog = self.catalog(two_editions())
        cache = find_passages({}, edition_reports(catalog, ["2026-01", "2026-02"]), FakeSearch(catalog), series=[HENRY_HUB])
        search = FakeSearch(catalog)
        with mock.patch("scripts.forecasts.passages.RERANK_CANDIDATES", 60):
            find_passages(cache, edition_reports(catalog, ["2026-01", "2026-02"]), search, series=[HENRY_HUB])
        self.assertEqual(len(search.calls), 2)

    def test_changing_one_series_selection_searches_that_series_again_and_no_other(self):
        catalog = self.catalog(two_editions())
        reports = edition_reports(catalog, ["2026-01", "2026-02"])
        cache = find_passages({}, reports, FakeSearch(catalog))
        search = FakeSearch(catalog)
        sharper = {**SELECTION, HENRY_HUB.code: Selection("Henry Hub spot price outlook", (r"henry hub",))}
        with mock.patch("scripts.forecasts.passages.SELECTION", sharper):
            find_passages(cache, reports, search)
        self.assertEqual(search.calls, [(HENRY_HUB.code, (10,)), (HENRY_HUB.code, (20,))])

    def test_every_tracked_series_has_a_query_and_the_words_a_passage_about_it_uses(self):
        self.assertEqual(set(SELECTION), {one.code for one in TRACKED})

    def test_a_passage_from_another_edition_fails_the_run(self):
        catalog = self.catalog(two_editions())
        february = FakeSearch(catalog)(HENRY_HUB, [20])
        with self.assertRaisesRegex(ValueError, "2026-01 edition returned P20.page-2.1"):
            find_passages({}, edition_reports(catalog, ["2026-01"]), FakeSearch(catalog, answer=february), series=[HENRY_HUB])

    def test_extracted_tables_are_left_out_as_numbers_rather_than_words(self):
        catalog = self.catalog([*two_editions(), page(10, "2026-01", 9, "Henry Hub 3.9 4.1", kind="pdf_table")])
        found = edition_passages(find_passages({}, edition_reports(catalog, ["2026-01"]), FakeSearch(catalog), series=[HENRY_HUB]))
        self.assertEqual([p["ref"] for p in found["2026-01", HENRY_HUB.code]], ["P10.page-3.1"])

    def test_an_edition_whose_report_is_not_indexed_keeps_no_passages_until_it_is(self):
        catalog = self.catalog(two_editions())
        search = FakeSearch(catalog)
        cache = find_passages({}, edition_reports(catalog, ["2026-03"]), search, series=[HENRY_HUB])
        self.assertEqual((search.calls, edition_passages(cache)), ([], {("2026-03", HENRY_HUB.code): []}))
        self.assertEqual(report_links(cache), {"2026-03": None})
        indexed = self.catalog([*two_editions(), page(30, "2026-03", 1, "Henry Hub rose in March.")])
        found = edition_passages(find_passages(cache, edition_reports(indexed, ["2026-03"]), FakeSearch(indexed), series=[HENRY_HUB]))
        self.assertEqual([p["ref"] for p in found["2026-03", HENRY_HUB.code]], ["P30.page-1.1"])

    def test_a_failed_search_keeps_the_searches_made_before_it(self):
        catalog = self.catalog(two_editions())
        saved, search = [], FakeSearch(catalog)

        def failing(series, snapshots):
            if snapshots == [20]:  # February's report
                raise TimeoutError("rerank timed out")
            return search(series, snapshots)
        with self.assertRaises(TimeoutError):
            find_passages({}, edition_reports(catalog, ["2026-01", "2026-02"]), failing, series=[HENRY_HUB],
                          save=saved.append)
        self.assertEqual(list(saved[-1]["entries"]), ["2026-01 NGHHUUS"])

    def test_the_estimate_prices_only_the_searches_still_to_make(self):
        catalog = self.catalog(two_editions())
        reports = edition_reports(catalog, ["2026-01", "2026-02", "2026-03"])  # March has no report yet
        with mock.patch.dict("os.environ", {"RAG_RERANK_USD_PER_SEARCH": "0.0025"}):
            first = estimate(to_search({}, reports, series=[HENRY_HUB]), reports)
            cache = find_passages({}, reports, FakeSearch(catalog), series=[HENRY_HUB])
            rerun = estimate(to_search(cache, reports, series=[HENRY_HUB]), reports)
        self.assertEqual((first["searches"], first["rerank_usd"]), (2, 0.005))
        self.assertGreater(first["embedding_tokens"], 0)
        self.assertEqual(rerun, {"searches": 0, "editions": 0, "series": 0, "rerank_usd": 0.0, "embedding_tokens": 0, "embedding_usd": 0.0,
                                 "total_usd": 0.0})


class ReportSearchTests(unittest.TestCase):
    """The search the finder runs: hybrid candidates and the reranker, offline on a tiny index."""

    def index(self, records):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        return tiny_index(root, records)

    def test_tables_and_passages_not_about_the_series_never_reach_the_reranker(self):
        keywords, collection = self.index([
            *two_editions(), page(10, "2026-01", 9, "Henry Hub natural gas spot price 3.9 4.1 4.3", kind="pdf_table"),
            page(10, "2026-01", 5, "Gasoline prices fall as crude oil prices decline.")])
        reranker = PretendReranker()
        shown = ReportSearch(keywords, collection, reranker)(HENRY_HUB, [10])
        self.assertEqual(list(reranker.calls[0]["passages"]), ["P10.page-3.1"])
        self.assertEqual(list(shown), ["P10.page-3.1"])
        self.assertEqual(reranker.calls[0]["query"], SELECTION[HENRY_HUB.code].query)

    def test_chart_text_and_other_inventories_are_not_words_about_gas_storage(self):
        keywords, collection = self.index([
            page(10, "2026-01", 25, "-35\n\n-25\n\n-15\n\n5\n\n15 net storage builds\n\nnet storage withdrawals\n\n"
                                    "2021 2022 2023 2024 2025"),
            page(10, "2026-01", 5, "We forecast that global oil inventory builds will average 2.8 million b/d. Oil "
                                   "inventories rise."),
            page(10, "2026-01", 12, "We expect natural gas inventories to end the withdrawal season 2% below the "
                                    "five-year average. Cold weather drew down storage."),
            # The natural gas section speaks of "U.S. inventories" without repeating whose.
            page(10, "2026-01", 9, "This October, U.S. inventories ended the month 4% above the five-year average. "
                                   "Natural gas production grew.")])
        reranker = PretendReranker()
        shown = ReportSearch(keywords, collection, reranker)(STORAGE, [10])
        self.assertEqual(sorted(reranker.calls[0]["passages"]), ["P10.page-12.1", "P10.page-9.1"])
        self.assertEqual(sorted(shown), ["P10.page-12.1", "P10.page-9.1"])

    def test_only_words_about_inflation_itself_are_about_the_price_index(self):
        keywords, collection = self.index([
            page(10, "2026-01", 16, "On a year-over-year basis, we assume consumer price index (CPI) inflation will rise by "
                                    "2.5% in 2025 and by 2.8% in 2026. Rising CPI inflation is accompanied by tighter "
                                    "monetary policy and higher interest rates."),
            # Nearly every table's notes name the index as a source and say that prices are not adjusted for it.
            page(10, "2026-01", 30, "Retail heating oil prices are from the Bureau of Labor Statistics, Consumer Price Index. "
                                    "Prices are not adjusted for\ninflation."),
            page(10, "2026-01", 6, "We forecast that this summer's inflation-adjusted gasoline price will be the lowest "
                                   "since 2020 as GDP growth slows."),
            page(10, "2026-01", 11, "Residential electricity prices rise by about the same as the expected rate of inflation.")])
        shown = ReportSearch(keywords, collection, PretendReranker())(ECONOMY[0], [10])
        self.assertEqual(list(shown), ["P10.page-16.1"])

    def test_wti_is_found_by_its_own_name_and_not_by_crude_oil_prices_or_a_table_note(self):
        keywords, collection = self.index([
            page(10, "2026-01", 3, "WTI prices average $62 per barrel in our forecast, down from $70 per barrel."),
            # The report's lines break inside the name.
            page(10, "2026-01", 4, "We expect the West\nTexas Intermediate price to fall next year."),
            page(10, "2026-01", 5, "We expect crude oil prices to fall. The Brent crude oil price averages $74 per barrel."),
            page(10, "2026-01", 6, "Operators drill fewer wells in the Permian, where most WTI is produced."),
            page(10, "2026-01", 36, "WTI and Brent crude oil spot prices, the Mt. Belvieu propane spot price, and the Henry "
                                    "Hub natural gas spot price are from Refinitiv."),
            page(10, "2026-01", 60, "EIA defines surplus capacity as production brought online within 30 days. WTI Front "
                                    "Month Futures Price ($ per barrel) 69.95 71.21.")])
        reranker = PretendReranker()
        shown = ReportSearch(keywords, collection, reranker)(WTI, [10])
        self.assertEqual(sorted(reranker.calls[0]["passages"]), ["P10.page-3.1", "P10.page-4.1"])
        self.assertEqual(sorted(shown), ["P10.page-3.1", "P10.page-4.1"])

    def test_with_nothing_about_the_series_it_shows_nothing_and_ranks_nothing(self):
        keywords, collection = self.index([page(10, "2026-01", 5, "Gasoline prices fall as crude oil prices decline."),
                                          page(10, "2026-01", 9, "Henry Hub 3.9 4.1", kind="pdf_table")])
        reranker = PretendReranker()
        search = ReportSearch(keywords, collection, reranker)
        self.assertEqual((search(HENRY_HUB, [10]), reranker.calls), ({}, []))
        self.assertEqual(search.usage, {"searches": 1, "reranked": 0, "search_units": 0, "unreported_units": 0})

    def test_the_search_stays_within_the_editions_report(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        records = [*two_editions(),
                   Passage("eia_news:30:h:1", "Henry Hub\n\nHenry Hub natural gas spot price forecast and why",
                           {"source_id": "eia_news", "snapshot_id": 30, "title": "News",
                            "canonical_url": "https://www.eia.gov/news/30", "published_on": "2026-01-20"})]
        keywords, collection = tiny_index(root, records)
        with open_keyword_index(keywords) as (_, catalog):
            reports = edition_reports(catalog, ["2026-01"])
        cache = find_passages({}, reports, ReportSearch(keywords, collection, PretendReranker()), series=[HENRY_HUB])
        self.assertEqual([p["ref"] for p in edition_passages(cache)["2026-01", HENRY_HUB.code]], ["P10.page-3.1"])


class CommandTests(unittest.TestCase):
    """python -m scripts.forecasts --find-passages CACHE: an estimate unless --paid, then the searches."""

    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        tests = test_forecast_files.SeriesFileTests("three_editions")  # an archive of the 2026-01 to 2026-03 editions
        tests.setUp()
        tests.three_editions()
        tests.db.execute(f"VACUUM INTO '{self.folder / 'archive.sqlite3'}'")
        tests.doCleanups()
        self.keywords, _ = tiny_index(self.folder, two_editions())  # reports for January and February only
        self.cache = self.folder / "passages.json"

    def command(self, *extra):
        output = io.StringIO()
        # The keys file is never read in tests, so no key reaches a search.
        with redirect_stdout(output), mock.patch.dict("os.environ", {"RAG_RERANK_USD_PER_SEARCH": "0.0025"}), \
                mock.patch("scripts.forecasts.__main__.load_dotenv") as load:
            main(["--db", str(self.folder / "archive.sqlite3"), "--find-passages", str(self.cache), *extra])
        self.assertEqual(load.called, "--paid" in extra)
        return output.getvalue()

    def test_without_paid_it_prints_the_estimate_and_searches_nothing(self):
        with mock.patch("scripts.forecasts.passages.index_search", side_effect=AssertionError("searched")):
            printed = self.command()
        self.assertIn("14 searches to make (2 editions with a report, 7 series), at most about $0.04 (estimate)", printed)
        self.assertFalse(self.cache.exists())

    def test_the_price_index_is_searched_only_when_named(self):
        with mock.patch("scripts.forecasts.passages.index_search", side_effect=AssertionError("searched")):
            printed = self.command("--series", "CICPIUS")
        self.assertIn("2 searches to make (2 editions with a report, 1 series)", printed)

    def test_passages_kept_for_the_price_index_never_hold_up_the_explorers_files(self):
        with closing(open_corpus(self.folder / "archive.passages.sqlite3")) as catalog:
            with mock.patch("scripts.forecasts.passages.index_search", return_value=FakeSearch(catalog)):
                self.command("--paid")
            cache = json.loads(self.cache.read_text())
            # Found by hand, so no night refreshes it when the report changes.
            cache["entries"]["2026-01 CICPIUS"] = {**cache["entries"]["2026-01 NGHHUUS"], "series": "CICPIUS", "documents": "old"}
            self.assertIn("P10.page-3.1", report_texts(catalog, cache)["2026-01"])

    def test_paid_searches_saves_the_cache_and_a_rerun_searches_nothing(self):
        with closing(open_corpus(self.folder / "archive.passages.sqlite3")) as catalog:
            search = FakeSearch(catalog)
            with mock.patch("scripts.forecasts.passages.index_search", return_value=search):
                self.command("--paid")
        self.assertEqual(len(search.calls), 14)
        cache = json.loads(self.cache.read_text())
        self.assertEqual(len(cache["entries"]), 21)  # March, without a report in the index, keeps none for now
        with mock.patch("scripts.forecasts.passages.index_search", side_effect=AssertionError("searched")):
            printed = self.command("--paid")
        self.assertIn("No searches to make", printed)
        # The files then list each edition's passages from the cache, without a search.
        out = self.folder / "files"
        main(["--db", str(self.folder / "archive.sqlite3"), "--files", str(out), "--passages", str(self.cache),
              "--built-at", "2026-12-17T03:30:00Z"])
        editions = json.loads((out / "NGHHUUS.json").read_text())["editions"]
        self.assertEqual([[p["ref"] for p in e["passages"]] for e in editions],
                         [["P10.page-3.1"], ["P20.page-2.1"], []])

        # Only the selected, screened text travels with the files, even though the report has other pages.
        january = json.loads((out / "report_2026_01.json").read_text())
        self.assertIn("Henry Hub", january["P10.page-3.1"])
        self.assertNotIn("P20.page-2.1", january)
        self.assertNotIn("P11.7", january)
        report = out / "report_2026_01.json"
        for invalid in [{"P20.page-2.1": "wrong edition"}, {"P10.page-3.1": " "}]:
            report.write_text(json.dumps(invalid))
            self.assertTrue(any(report.name in problem for problem in check_files(out)))
        report.write_text("{}")
        self.assertEqual(check_files(out), [])

    def test_the_spend_keeps_provider_reported_usage_apart_from_unknown_costs(self):
        calls = [{"kind": "rerank", "model": "r", "cost_usd": 0.0025, "cost_source": "estimate"},
                 {"kind": "rerank", "model": "r", "cost_usd": 0.0025, "cost_source": "estimate"},
                 {"kind": "embedding", "model": "e", "cost_usd": 0.0000003, "cost_source": "estimate"},
                 {"kind": "embedding", "model": "e", "cost_usd": None, "cost_source": None}]
        usage = {"searches": 3, "reranked": 2, "search_units": 1, "unreported_units": 1}
        self.assertEqual(spend(calls, usage), [
            "3 searches, 2 reranked (the rest had no passage about the series)",
            "Rerank: 2 calls, $0.005000 priced from 1 search units Cohere reported and 1 calls it reported none for "
            "(priced by their tokens, or at the most they can cost)",
            "Embedding: 2 calls, $0.000000 priced from tokens OpenAI reported, "
            "1 calls reported no usage, so their cost is unknown"])


if __name__ == "__main__":
    unittest.main()
