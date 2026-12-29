"""A keyword index whose files are empty (after a full disk or a power cut) is rebuilt by the nightly build, and the
nightly run and the site refuse to read one clearly instead of failing on a bare read error."""

from pathlib import Path
import tempfile
import unittest

from scripts.deploy import bundle
from scripts.deploy.fixture import PUBLIC, fixture_index
from scripts.retrieval import keyword
from scripts.retrieval.corpus import Passage, corpus_path, save_corpus
from scripts.retrieval.keyword import build_keyword_index, keyword_index_path, open_keyword_index

TEXTS = ["Gas prices fell.", "Oil rose.", "Henry Hub spot prices averaged three dollars."]
EMPTIED = (*keyword.MODEL_FILES, "passages.sqlite3")


def build(root, **options):
    records = [Passage(f"p{i}", text, {"snapshot_id": 1, "source_id": "ons"}) for i, text in enumerate(TEXTS)]
    save_corpus(corpus_path(root / "a.sqlite3"), records)
    build_keyword_index(keyword_index_path(root / "a.sqlite3"), corpus_path(root / "a.sqlite3"), **options)
    return keyword_index_path(root / "a.sqlite3")


def generation(path):
    return path.parent / path.read_text().strip()


class EmptyFileTests(unittest.TestCase):
    def setUp(self):
        keyword._load_model.cache_clear()  # each case opens a generation afresh

    def test_a_generation_with_an_empty_file_is_built_again(self):
        for name in EMPTIED:
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                path = build(root)
                first = path.read_text()
                (generation(path) / name).write_bytes(b"")
                build(root, unless_unchanged=True)
                self.assertNotEqual(path.read_text(), first)
                hits = keyword.search_bm25("Henry Hub", 3, index_path=path)
                self.assertEqual([hit.id for hit in hits], ["p2"])

    def test_opening_a_generation_with_an_empty_model_file_says_so(self):
        for name in keyword.MODEL_FILES:
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                keyword._load_model.cache_clear()
                path = build(Path(tmp))
                (generation(path) / name).write_bytes(b"")
                with self.assertRaisesRegex(keyword.Damaged, "keyword index in .* cannot be read"):
                    with open_keyword_index(path):
                        pass

    def test_a_bundle_with_an_empty_keyword_file_is_refused_clearly(self):
        for name in ("data.csc.index.npy", "vocab.index.json"):
            with self.subTest(name), tempfile.TemporaryDirectory() as tmp:
                keyword._load_model.cache_clear()
                index = fixture_index(Path(tmp), PUBLIC)
                (generation(index.keywords) / name).write_bytes(b"")
                with self.assertRaisesRegex(bundle.BundleError, "keyword index .* cannot be read"):
                    bundle.describe(index, "v1")


if __name__ == "__main__":
    unittest.main()


class ResearchSearchTests(unittest.TestCase):
    """A damaged keyword index met by a search after the draft was saved keeps the draft, marked cut short, as any
    other failed search does; with no draft saved, the error stops the run."""

    def run_search(self, fallback):
        from types import SimpleNamespace
        from unittest import mock

        from langchain_core.messages import AIMessage

        from scripts.rag_assistant.research_agent.utils import nodes

        run = SimpleNamespace(retrievals=1, fallback=fallback, outcome=None, open_search_due=True,
                              correction_due=False)
        state = {"messages": [AIMessage(content="", tool_calls=[{"name": "search_articles", "args": {}, "id": "c1"}])]}
        runtime = SimpleNamespace(context=SimpleNamespace(run=run, scope=None))
        damaged = keyword.Damaged("The keyword index in /x cannot be read: EOFError.")
        with mock.patch.object(nodes, "invoke_tool", side_effect=damaged):
            return nodes.search(state, runtime), run, nodes

    def test_a_saved_draft_is_kept_marked_cut_short(self):
        draft = {"answer": "Gas fell.", "cited": None, "outcome": "answered"}
        result, run, nodes = self.run_search(draft)
        self.assertEqual(result, {"answer": "Gas fell.", "cited": None, "trace": [nodes.CUT_SHORT]})
        self.assertEqual(run.outcome, "answered")

    def test_with_no_draft_the_damage_stops_the_run(self):
        with self.assertRaises(keyword.Damaged):
            self.run_search(None)
