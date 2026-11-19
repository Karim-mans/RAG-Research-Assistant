from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from scripts import ingest_eia as eia


URL = f"{eia.ARTICLE}?id=42"
DAY = date(2025, 1, 2)
ARTICLE = b"""
<div class="tie-article">
 <span class="date">January 2, 2025</span><h1>Storage report</h1>
 <p><img src="images/a.svg" alt="Storage by year"></p>
 <div class="source">Source: <a href="/data/storage.csv">Storage survey</a><br>Units: Bcf</div>
 <p>The article reports 400 Bcf.</p>
 <img src="images/b.png"><hr>
 <figure><iframe src="/interactive"></iframe><figcaption>Source: second survey</figcaption></figure>
 <table><tr><th>Year</th><th>Storage (Bcf)</th></tr><tr><td>2024</td><td>400</td></tr></table>
</div>
"""


class EiaTest(unittest.TestCase):
    def test_chart_attribution_and_published_table(self):
        doc = eia.parse_article(ARTICLE, URL, DAY)
        first, unknown, interactive = doc["visuals"]
        self.assertEqual(first["asset_url"], "https://www.eia.gov/todayinenergy/images/a.svg")
        self.assertIn("Units: Bcf", first["caption_and_credit"])
        self.assertEqual(first["caption_links"][0]["url"], "https://www.eia.gov/data/storage.csv")
        self.assertIsNone(unknown["caption_and_credit"])
        self.assertIsNone(unknown["description"])
        self.assertEqual(interactive["caption_and_credit"], "Source: second survey")
        self.assertEqual(doc["paragraphs"], ["The article reports 400 Bcf."])
        self.assertEqual(doc["tables"][0]["rows"][1][1]["text"], "400")

    def test_rss_missing_id_uses_archive_title_and_day(self):
        feed = b"""<rss><channel><item><title>Storage report</title>
          <link>https://www.eia.gov/todayinenergy/detail.php?id=</link>
          <pubDate>Thu, 02 Jan 2025 09:00:00 EST</pubDate></item></channel></rss>"""
        archive = b"""<ul><li><span class="date">January 2, 2025</span>
          <h2><a href="detail.php?id=42">Storage report</a></h2></li></ul>"""
        with patch.object(eia, "fetch", side_effect=[feed, archive]):
            items = list(eia.feed_articles("https://www.eia.gov/feed", "https://www.eia.gov/todayinenergy/archive.php"))
        stamp = datetime(2025, 1, 2, 14, tzinfo=timezone.utc)
        self.assertEqual(items, [(stamp, "Storage report", URL)])
        meta = eia.parse_article(ARTICLE, URL, items[0][0])["metadata"]
        self.assertEqual((meta["published_at"], meta["published_at_source"]), (stamp.isoformat(), "rss"))

    def test_repeat_correction_and_reversion(self):
        changed = ARTICLE.replace(b"400 Bcf.", b"401 Bcf.")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.sqlite3"
            with patch.object(eia, "fetch", side_effect=[ARTICLE, ARTICLE, changed, ARTICLE]):
                for _ in range(4):
                    eia.ingest([(DAY, "Storage report", URL)], path)
            with sqlite3.connect(path) as db:
                versions = db.execute("SELECT raw_html FROM snapshots ORDER BY id").fetchall()
            self.assertEqual(versions, [(ARTICLE,), (changed,), (ARTICLE,)])

    def test_incomplete_rss_date_uses_linked_article_date(self):
        feed = f"""<rss><channel><item><title>Storage report</title><link>{URL}</link>
          <pubDate>Thu, 02 Jan 09:00:00 EST</pubDate></item></channel></rss>""".encode()
        with patch.object(eia, "fetch", return_value=feed):
            (expected, _, url), = eia.feed_articles("https://www.eia.gov/feed", "unused")
        self.assertIsNone(expected)
        doc = eia.parse_article(ARTICLE, url, expected)
        self.assertEqual(doc["published_on"], "2025-01-02")
        self.assertIsNone(doc["metadata"]["published_at"])

    def test_page_metadata_preserves_labels_and_prefers_publisher_timestamp(self):
        body = ARTICLE.replace(b"<h1>", b'<div class="article-type">In-brief analysis</div><h1>')
        body = body.replace(b"</table>", b"""</table>
          <p>Principal contributors: Alice Nguyen and Sam Kaur</p>
          <p><strong>Tags: </strong><a href="?tg=gas">natural gas</a>, <a href="?tg=stocks">stocks</a></p>""")
        head = b"""<html lang="en-US"><head>
          <meta property="article:published_time" content="2025-01-02T08:00:00-05:00">
          <meta property="article:modified_time" content="2025-01-03T10:15:00Z">
          </head><body>"""
        raw = head + body + b"</body></html>"
        stamp = datetime(2025, 1, 2, 14, tzinfo=timezone.utc)
        meta = eia.parse_article(raw, URL, stamp)["metadata"]
        self.assertEqual(meta["document_id"], "eia_news:42")
        self.assertEqual(meta["authors"], ["Alice Nguyen", "Sam Kaur"])
        self.assertEqual(meta["publisher_tags"], ["natural gas", "stocks"])
        self.assertEqual((meta["document_type"], meta["publisher_document_type"]), ("article", "In-brief analysis"))
        self.assertEqual(meta["language"], "en-us")
        self.assertEqual((meta["published_at"], meta["published_at_source"]), ("2025-01-02T13:00:00+00:00", "article"))
        self.assertEqual(meta["updated_at"], "2025-01-03T10:15:00+00:00")

    def test_offline_migration_preserves_evidence_and_feed_time_survives_archive_run(self):
        doc = eia.parse_article(ARTICLE, URL, DAY)
        old = {k: v for k, v in doc.items() if k != "metadata"}
        body = json.dumps(old, ensure_ascii=False, sort_keys=True)
        digest = hashlib.sha256(body.encode()).hexdigest()
        retrieved = "2025-01-05T12:00:00+00:00"
        with sqlite3.connect(":memory:") as db:
            db.execute("""CREATE TABLE snapshots(id INTEGER PRIMARY KEY, url TEXT, retrieved_at TEXT,
                       content_hash TEXT, document_json TEXT, raw_html BLOB)""")
            db.execute("INSERT INTO snapshots VALUES (7, ?, ?, ?, ?, ?)", (URL, retrieved, digest, body, ARTICLE))
            db.commit()
            with patch.object(eia, "fetch", side_effect=AssertionError("Migration must be offline")):
                self.assertEqual(eia.prepare_database(db), 1)
                self.assertEqual(eia.prepare_database(db), 0)
            self.assertFalse(eia.store_article(db, doc, ARTICLE))
            stamp = datetime(2025, 1, 2, 14, tzinfo=timezone.utc)
            self.assertFalse(eia.store_article(db, eia.parse_article(ARTICLE, URL, stamp), ARTICLE))
            self.assertFalse(eia.store_article(db, doc, ARTICLE))
            self.assertEqual(db.execute("SELECT id, url, retrieved_at, content_hash, raw_html FROM snapshots")
                             .fetchall(), [(7, URL, retrieved, digest, ARTICLE)])
            self.assertEqual(db.execute("SELECT document_id, published_at, updated_at FROM document_metadata")
                             .fetchone(), ("eia_news:42", stamp.isoformat(), None))
