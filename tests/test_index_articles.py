from dataclasses import replace
from contextlib import closing
from datetime import date
import os
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import chromadb
import tiktoken

from scripts.indexing import chunking, embeddings, export
from scripts.ingestion.collectors import eia_news as eia
from scripts.ingestion.storage import prepare_database, store_article


class PassageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.encoding = tiktoken.encoding_for_model(embeddings.MODEL)

    def test_overlap_is_a_complete_cited_sentence(self):
        tail = 'The U.S. average was $3.25 per gallon.'
        paragraphs = ["Demand rose. " * 50 + tail, "Exports fell. " * 40]
        chunks = list(chunking.chunks_with_overlap("Oil", paragraphs, None, self.encoding))
        first, second = chunks
        self.assertEqual(first.overlap, "")
        self.assertEqual(second.overlap, tail)
        self.assertEqual((second.paragraph_start, second.paragraph_end), (1, 2))
        self.assertEqual(second.text, "Oil\n\n" + tail + "\n\n" + paragraphs[1].strip())
        self.assertTrue(first.text.endswith(tail))
        self.assertLessEqual(len(self.encoding.encode_ordinary(second.text)), chunking.TOKEN_LIMIT)

    def test_overlap_limits_and_incomplete_endings(self):
        # Set the body limit to the exact size of the next paragraph. It has to fit whole.
        full = "Exports fell. " * 50
        size = len(self.encoding.encode_ordinary("Oil\n\n" + full.strip()))
        with patch.object(chunking, "TOKEN_LIMIT", size):
            _, second = chunking.chunks_with_overlap("Oil", ["Prior fact.", full], None, self.encoding)
        self.assertEqual((second.overlap, second.paragraph_start), ("", 2))
        for tail in ("demand " * 55 + "increased.", "Preliminary estimate"):
            with self.subTest(tail=tail):
                chunks = list(chunking.chunks_with_overlap("Oil", ["Demand rose. " * 42 + tail, full],
                                                        None, self.encoding))
                self.assertEqual(len(chunks), 2)
                self.assertEqual(chunks[1].overlap, "")

    def test_long_paragraph_overlaps_within_its_own_source_range(self):
        paragraph = " ".join(f"Storage reached {i} Bcf." for i in range(120))
        chunks = list(chunking.chunks_with_overlap("Storage", [paragraph], None, self.encoding))
        recovered = []
        for i, chunk in enumerate(chunks):
            self.assertEqual((chunk.paragraph_start, chunk.paragraph_end), (1, 1))
            body = chunk.text.partition("\n\n")[2]
            if i:
                self.assertTrue(chunk.overlap and chunks[i - 1].text.endswith(chunk.overlap))
                self.assertTrue(body.startswith(chunk.overlap + " "))
                self.assertLessEqual(len(self.encoding.encode_ordinary(chunk.overlap)), chunking.OVERLAP_LIMIT)
            self.assertLessEqual(len(self.encoding.encode_ordinary(chunk.text)), chunking.TOKEN_LIMIT)
            recovered.append(body.removeprefix(chunk.overlap).strip())
        self.assertGreater(len(chunks), 1)
        self.assertEqual(" ".join(recovered), paragraph)

    def test_paragraph_spans_and_long_unicode_passage(self):
        # Include multi-token characters and literal special-token text from a publisher.
        long_text = "🛢️天然气" * 200 + "<|endoftext|>"
        chunks = list(chunking.article_chunks(
            "Energy " * 100, ["First.", "Second.", long_text, "Author: A"], "Author: A", self.encoding
        ))
        first_text, start, end = chunks[0]
        self.assertEqual((first_text.split("\n\n", 1)[1], start, end), ("First.\n\nSecond.", 1, 2))
        self.assertEqual("".join(text.split("\n\n", 1)[1] for text, _, _ in chunks[1:]), long_text)
        self.assertTrue(all((start, end) == (3, 3) for _, start, end in chunks[1:]))
        self.assertTrue(all(len(self.encoding.encode_ordinary(text)) <= chunking.TOKEN_LIMIT for text, _, _ in chunks))

    def test_export_reads_the_archive_and_reports_unprepared_files(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from pathlib import Path

        from scripts.ingestion.evidence import prepare_files
        from scripts.ingestion.storage import store_asset

        with tempfile.TemporaryDirectory() as tmp:
            archive, corpus = Path(tmp) / "archive.sqlite3", Path(tmp) / "archive.passages.sqlite3"
            with closing(sqlite3.connect(archive)) as db:
                prepare_database(db)
                store_asset(db, Path(tmp), "fed", "projections", "https://example.org/sep.json",
                            b'{"rate": 4.25}', Path("fed"), "sep.json", {"title": "Projections"})
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(export.export_corpus(archive, corpus, self.encoding), 0)
            self.assertIn("1 downloaded source files have no prepared snapshot", output.getvalue())
            with closing(sqlite3.connect(archive)) as db:
                self.assertEqual(prepare_files(db, Path(tmp)), 1)
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(export.export_corpus(archive, corpus, self.encoding), 1)
            self.assertEqual(output.getvalue(), "")

    def test_beas_saved_table_is_never_exported_and_the_other_sources_passages_are_unchanged(self):
        from pathlib import Path

        from scripts.economy.inflation import us_pce
        from scripts.ingestion.evidence import prepare_files
        from scripts.ingestion.storage import store_asset

        reply = (Path(__file__).parent / "fixtures" / "collectors" / "bea" / "T20804_M_2023-2026.json").read_bytes()
        html = b"""<div class="tie-article"><span class="date">January 2, 2025</span>
                   <h1>Storage report</h1><p>Inventories reached 400 Bcf.</p></div>"""
        with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(Path(tmp) / "archive.sqlite3")) as db:
            db.row_factory = sqlite3.Row
            prepare_database(db)
            store_article(db, eia.parse_article(html, f"{eia.ARTICLE}?id=42", date(2025, 1, 2)), html)
            store_asset(db, Path(tmp), "bls", "index_series", "https://api.bls.gov/CUUR0000SA0", b'{"Results": {}}',
                        Path("bls"), "CUUR0000SA0.json", {"series_id": "CUUR0000SA0"})
            prepare_files(db, Path(tmp))
            before = [(p.id, p.text, p.metadata) for p in export.passages(db, self.encoding)]
            # The collector's own call (bea.collect), turned into a snapshot as every downloaded file is.
            store_asset(db, Path(tmp), "bea", "index_series", "https://apps.bea.gov/api/data?TableName=T20804",
                        reply, Path("research_sources/bea"), "T20804.json", {"series_id": "T20804"})
            self.assertEqual(prepare_files(db, Path(tmp)), 1)
            after = [(p.id, p.text, p.metadata) for p in export.passages(db, self.encoding)]
            # The Inflation page still reads BEA's figures from the snapshot.
            self.assertEqual(us_pce(db)["series_id"], "DPCERG")
        self.assertEqual({meta["source_id"] for _, _, meta in before}, {"eia_news", "bls"})
        self.assertEqual(after, before)

    def test_chroma_preserves_citations_and_embeds_only_missing_records(self):
        url = f"{eia.ARTICLE}?id=42"
        html = b"""<div class="tie-article"><span class="date">January 2, 2025</span>
                   <h1>Storage report</h1><p>Inventories reached 400 Bcf.</p></div>"""
        with closing(sqlite3.connect(":memory:")) as db:
            db.row_factory = sqlite3.Row
            prepare_database(db)
            for raw in (html, html.replace(b"400", b"401")):
                doc = eia.parse_article(raw, url, date(2025, 1, 2))
                store_article(db, doc, raw)
            records = list(export.passages(db, self.encoding))
        self.assertEqual(len(records), 2)
        self.assertNotEqual(records[0].id, records[1].id)

        with tempfile.TemporaryDirectory() as path, patch.dict(os.environ, {"OPENAI_API_KEY": "test"}):
            client = chromadb.PersistentClient(path=path)
            embedding = embeddings.OpenAIEmbeddingFunction(model_name=embeddings.MODEL, api_key_env_var="OPENAI_API_KEY")
            collection = client.create_collection(embeddings.COLLECTION, embedding_function=embedding)
            result = SimpleNamespace(data=[SimpleNamespace(embedding=[1.0, 0.0])])
            with patch("openai.resources.embeddings.Embeddings.create", return_value=result) as api:
                self.assertEqual(embeddings.index_passages(collection, records[:1]), (1, 0))
                self.assertEqual(embeddings.index_passages(collection, records), (1, 1))
                self.assertEqual(embeddings.index_passages(collection, records), (0, 2))
                # Same ID, new heading: the passage is embedded again.
                changed = [replace(records[0], text=records[0].text + " "), records[1]]
                self.assertEqual(embeddings.index_passages(collection, changed), (1, 1))
                self.assertEqual([call.kwargs["input"] for call in api.call_args_list],
                                 [[records[0].text], [records[1].text], [changed[0].text]])
                # Same text, new metadata (an export that dates a file): stored as given, nothing embedded.
                dated = [replace(r, metadata={**r.metadata, "published_on": "2025-01-03"}) for r in changed]
                del dated[1].metadata["document_id"]
                self.assertEqual(embeddings.index_passages(collection, dated), (0, 2))
                self.assertEqual(api.call_count, 3)
                stored = collection.get(ids=[r.id for r in dated], include=["metadatas"])
                self.assertEqual(dict(zip(stored["ids"], stored["metadatas"])), {r.id: r.metadata for r in dated})
                hits = collection.query(query_texts=["Gas storage?"], n_results=2)
                api.assert_called_with(model=embeddings.MODEL, input=["Gas storage?"])
            self.assertEqual({m["snapshot_id"] for m in hits["metadatas"][0]}, {1, 2})
            self.assertTrue(all(m["canonical_url"] == url for m in hits["metadatas"][0]))
            self.assertEqual(set(hits["documents"][0]), {r.text for r in changed})
        self.assertIn("\nU.S. Energy Information Administration (EIA), Today in Energy · published 2 January 2025\n\n",
                      records[0].text)

    def test_context_line_names_the_publisher_and_a_date_in_words(self):
        line = export.context_line
        self.assertEqual(line({"source_id": "bls", "title": "Consumer Price Index — March 2026",
                               "reference_period": "2026-03", "published_on": "2026-04-10"}),
                         "U.S. Bureau of Labor Statistics (BLS) · reports on March 2026")
        self.assertEqual(line({"source_id": "fed", "title": "Minutes of the Federal Open Market Committee — 2026-01-28",
                               "published_on": "2026-02-18"}),
                         "Federal Reserve, Federal Open Market Committee (FOMC) · 28 January 2026")
        self.assertEqual(line({"source_id": "new", "title": "Untitled"}), "new")
        text = export.with_context("Report · PDF p. 2\n\nPrices rose.\n\nThen fell.", {"source_id": "clew", "title": "Report",
                                                                                         "published_on": "2025-01-10"})
        self.assertEqual(text, "Report · PDF p. 2\nClean Energy Wire · published 10 January 2025\n\nPrices rose.\n\nThen fell.")
