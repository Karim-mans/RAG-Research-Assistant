"""A tiny public index with hand-written vectors, for tests and for checking the production image without real data.

python -m scripts.deploy.fixture ROOT installs it where the app serves its bundles (ROOT/index) with an empty stand-in
for the full archive (ROOT/archive/eia.sqlite3). Nothing is embedded and no API is called, but its collection records
the real index's OpenAI embedding function, so OPENAI_API_KEY must be set (any value). With --forecasts DIR the bundle
also holds those Explorer files (web/src/forecast/fixtures), with the cards made from them, an empty document list, no
dated events, an invented news list and the date each section last changed.
"""

import argparse
import json
from pathlib import Path
import shutil
import sqlite3
from tempfile import TemporaryDirectory

import chromadb

from scripts.daily.sections import SECTIONS
from scripts.dated_events.events_file import FILE as EVENTS, events_file
from scripts.forecasts.cards import write_cards
from scripts.indexing.embeddings import article_embedder
from scripts.retrieval.corpus import Passage, corpus_path, save_corpus
from scripts.retrieval.keyword import build_keyword_index, keyword_index_path

from . import bundle
from .publish import DATES, NEWS

NEWS_LIST = {"format": "news/1", "built_at": "2026-04-08T03:30:00Z", "recent": [], "new": [
    {"source_id": "eia_news", "publisher": "EIA · Today in Energy", "title": "Storage ended winter above average",
     "url": "https://www.eia.gov/todayinenergy/detail.php?id=1", "published_on": "2026-04-07", "class": "new",
     "collected_on": "2026-04-08"},
    {"source_id": "ons", "publisher": "Office for National Statistics", "title": "Consumer price inflation, UK: February 2026",
     "url": "https://www.ons.gov.uk/economy/inflationandpriceindices/bulletins/consumerpriceinflation/february2026",
     "published_on": "2026-03-25", "class": "revised", "collected_on": "2026-04-08"}]}

PASSAGES = {
    "eia_news": ["Henry Hub averaged $3.52 in January.", "Storage ended winter above average."],
    "ons": ["UK CPI rose 3.0% in the 12 months to April."],
    "boe": ["The Monetary Policy Committee voted 5-4 to cut Bank Rate."],
}
PUBLIC = {source: texts for source, texts in PASSAGES.items() if source != "boe"}


def fixture_index(root, publishers=PASSAGES, embedding_function=None):
    """Corpus, keyword generation and Chroma collection over the given publishers' passages, like a real index.

    The collection records embedding_function (Chroma's default if None); the app opens it with the OpenAI one.
    """
    archive = root / "public.sqlite3"
    records = [Passage(f"{source}:{snapshot}:{i}", f"Heading\n\n{text}",
                       {"snapshot_id": snapshot, "source_id": source, "published_on": "2026-05-01"})
               for snapshot, (source, texts) in enumerate(publishers.items(), 1) for i, text in enumerate(texts)]
    save_corpus(corpus_path(archive), records)
    build_keyword_index(keyword_index_path(archive), corpus_path(archive))
    client = chromadb.PersistentClient(path=str(root / "chroma"))
    collection = client.create_collection("public-passages", configuration={"hnsw": {"space": "cosine"}},
                                          embedding_function=embedding_function)
    collection.add(ids=[r.id for r in records], documents=[r.text for r in records],
                   metadatas=[r.metadata for r in records],
                   embeddings=[[float(i + 1), 1.0, 0.5] for i in range(len(records))])
    client.close()
    return bundle.Index(archive, root / "chroma", "public-passages")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m scripts.deploy.fixture", description=__doc__)
    parser.add_argument("root", type=Path, help="The app's data folder")
    parser.add_argument("--forecasts", type=Path, help="Explorer files for the bundle to hold too")
    args = parser.parse_args(argv)
    root = args.root
    with TemporaryDirectory() as tmp:
        index = fixture_index(Path(tmp) / "built", PUBLIC, article_embedder())
        bundle.pack(index, bundle.FolderStore(Path(tmp) / "store"), "fixture")
        bundle.install(bundle.FolderStore(Path(tmp) / "store"), "fixture", root / "index")
    if args.forecasts:
        forecasts = root / "index" / "current" / "forecasts"
        shutil.copytree(args.forecasts, forecasts)
        write_cards(forecasts, forecasts)
        (forecasts / "documents.json").write_text(
            json.dumps({"format": "new-documents/1", "collected_on": "2026-04-08", "publishers": []}))
        (forecasts / NEWS).write_text(json.dumps(NEWS_LIST))
        (forecasts / EVENTS).write_text(json.dumps(events_file([])))  # no made-up event goes into a publication
        (forecasts / DATES).write_text(
            json.dumps({"format": "section-dates/1", "changed": dict.fromkeys(
                [name for name, section in SECTIONS.items() if not section.outside_bundles], "2026-04-08T03:30:00Z")}))
    archive = root / "archive" / "eia.sqlite3"
    archive.parent.mkdir(parents=True, exist_ok=True)
    sqlite3.connect(archive).close()
    print(f"Installed the fixture bundle under {root / 'index'}.")


if __name__ == "__main__":
    main()
