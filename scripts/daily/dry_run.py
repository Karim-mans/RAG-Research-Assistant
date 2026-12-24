"""Show what collecting a source would bring in, before it runs for real: each file with its size, the documents, their
passages, tokens and embedding cost, beside what an existing archive holds.

    uv run python -m scripts.daily.dry_run eia_gas_storage --folder /tmp/gas-storage --beside data/eia.sqlite3

It asks the publisher for the same pages as a real run and goes through the same licence gate, but saves into a new
folder: an archive of its own and every reply as it came, so that a page in an unexpected form can be read and kept
as a test sample. Nothing is embedded or paid for, and the existing archive's corpus is only read. A source whose
requests carry a key is refused.
"""

import argparse
from contextlib import closing
from datetime import date
from importlib import import_module
from pathlib import Path
import sqlite3
import sys

import tiktoken

from scripts.daily.growth import ALERT_PASSAGES, PAUSE_PASSAGES
from scripts.daily.spend import price
from scripts.indexing.embeddings import MODEL
from scripts.indexing.export import export_corpus
from scripts.ingestion.cli import SOURCES, refresh
from scripts.ingestion.common import fetch
from scripts.ingestion.storage import ROOT
from scripts.retrieval.corpus import corpus_path


def keeping(read, folder, sizes):
    """The reader, printing each reply's size and address and keeping the reply under its number."""
    folder.mkdir()

    def wrapped(url):
        try:
            raw = read(url)
        except Exception as error:
            print(f"{error}  {url}", flush=True)
            raise
        sizes.append(len(raw))
        (folder / f"{len(sizes):04}").write_bytes(raw)
        print(f"{len(sizes):04}  {len(raw):>12,} bytes  {url}", flush=True)
        return raw

    return wrapped


def show_collected(archive, encoding):
    """Export the throwaway archive and print what it holds."""
    corpus = corpus_path(archive)
    export_corpus(archive, corpus, encoding)
    with closing(sqlite3.connect(archive)) as db:
        for day, title in db.execute("SELECT published_on, title FROM document_metadata ORDER BY published_on, title"):
            print(f"{day}  {title}")
        documents = db.execute("SELECT count(DISTINCT document_id) FROM document_metadata").fetchone()[0]
    with closing(sqlite3.connect(corpus)) as db:
        counts = [len(encoding.encode_ordinary(text)) for text, in db.execute("SELECT text FROM passages")]
    print(f"{documents:,} documents, {len(counts):,} passages, {sum(counts):,} tokens, "
          f"${price(MODEL, sum(counts)):.5f} to embed. A nightly run warns above {ALERT_PASSAGES:,} new passages "
          f"and stops above {PAUSE_PASSAGES:,}.")


def show_existing(archive):
    """Print what each publisher already has in an archive's corpus, opened read-only."""
    corpus = corpus_path(archive)
    if not corpus.is_file():
        print(f"Nothing to compare with: there is no corpus at {corpus}.")
        return
    print(f"Already in {corpus}:")
    with closing(sqlite3.connect(f"{corpus.resolve().as_uri()}?mode=ro", uri=True)) as db:
        for source, documents, passages in db.execute("""
                SELECT r.source_id, count(DISTINCT r.snapshot_id), count(*) FROM passages AS p
                JOIN releases AS r ON r.snapshot_id = p.snapshot_id GROUP BY 1 ORDER BY 3 DESC"""):
            print(f"  {source:<16}{documents:>8,} documents{passages:>10,} passages")


def main(args=None):
    parser = argparse.ArgumentParser(prog="uv run python -m scripts.daily.dry_run", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", choices=SOURCES)
    parser.add_argument("--since", type=date.fromisoformat,
                        help="First publication date (default: the coverage start, or two months ago "
                             "for Clean Energy Wire)")
    parser.add_argument("--until", type=date.fromisoformat, default=date.today(), help="Last one (default: today)")
    parser.add_argument("--folder", type=Path, required=True, help="A new or empty folder for the throwaway archive")
    parser.add_argument("--beside", type=Path, default=ROOT / "data/eia.sqlite3",
                        help="The archive to compare with; only its corpus is read")
    args = parser.parse_args(args)
    collector = import_module(f"scripts.ingestion.collectors.{args.source}")
    if hasattr(collector, "KEY_SETTING"):
        # Its addresses carry the key, and a reply can repeat it. This command prints the one and keeps the other.
        parser.error(f"{args.source}'s requests carry a key, which this would show and save." + (
            f" Run python -m {collector.__name__} instead, which hides it and saves nothing."
            if hasattr(collector, "dry_run") else ""))
    if args.folder.exists() and (not args.folder.is_dir() or any(args.folder.iterdir())):
        parser.error(f"{args.folder} is not empty. A dry run starts from nothing.")
    args.folder.mkdir(parents=True, exist_ok=True)
    archive, sizes, problem = args.folder / "eia.sqlite3", [], None
    try:
        refresh(args.source, args.since, args.until, archive, server=True,
                read=keeping(fetch, args.folder / "replies", sizes))
    except Exception as error:  # what was saved before it is still worth showing
        problem = f"The collection failed: {type(error).__name__}: {error}"
    print(f"{len(sizes):,} files, {sum(sizes):,} bytes, kept in {args.folder / 'replies'}.")
    if archive.is_file():
        show_collected(archive, tiktoken.encoding_for_model(MODEL))
    show_existing(args.beside)
    if problem:
        print(problem)
    return 1 if problem else 0


if __name__ == "__main__":
    sys.exit(main())
