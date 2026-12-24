"""Build the forecast values table and data files from the STEO workbooks: uv run python -m scripts.forecasts.

By default it reads only the archive, makes no paid calls and replaces every row of forecast_values. The archive must already
be at the current schema (the ingestion command migrates it; back it up first). With --files DIR it then writes the
forecast data files into DIR, a new folder (format in docs/forecast-files.md), listing each edition's report passages
from the cache --passages names; --check DIR checks such a folder, for example the frontend's fixture files, and
changes nothing.

--find-passages CACHE finds each edition's report passages for each series instead (passages.py) and changes nothing
in the archive. Without --paid it only prints what the searches still to make would cost; with --paid it makes them
(embedding and reranking, paid) and saves the cache, which later runs reuse.
"""

import argparse
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import sys

from dotenv import load_dotenv

from scripts import gateway
from scripts.ingestion.storage import ROOT, SCHEMA_VERSION, schema_version
from scripts.retrieval.corpus import open_corpus
from scripts.retrieval.index import archive_index
from scripts.retrieval.keyword import open_catalog, open_keyword_index

from . import passages as report_passages
from .file_format import check_files
from .files import write_files
from .series import SERIES, TRACKED
from .steo import build_forecast_values


def find_report_passages(db, index, cache_path, *, paid, series=SERIES):
    """Print what finding the report passages still costs and, when paid, find them and save the cache."""
    editions = [e for (e,) in db.execute("SELECT DISTINCT edition FROM forecast_values ORDER BY edition")]
    with open_keyword_index(index.keywords) as (_, catalog):
        reports = report_passages.edition_reports(catalog, editions)
    cache = report_passages.read_cache(cache_path)
    stale = report_passages.to_search(cache, reports, series)
    cost = report_passages.estimate(stale, reports)
    if not cost["searches"]:
        print("No searches to make: every edition's passages are current")
    else:
        print(f"{cost['searches']} searches to make ({cost['editions']} editions with a report, {cost['series']} series), "
              f"at most about ${cost['total_usd']:.2f} (estimate): rerank ${cost['rerank_usd']:.4f}, "
              f"embedding {cost['embedding_tokens']} tokens ${cost['embedding_usd']:.6f}")
    if not paid:
        if cost["searches"]:
            print("Nothing searched: add --paid to make these searches")
        return
    load_dotenv(ROOT / ".env")  # the embedding and rerank keys, as the other paid commands read them
    calls = []
    with gateway.metering(calls):
        search = report_passages.index_search(index) if cost["searches"] else None
        cache = report_passages.find_passages(cache, reports, search, series,
                                              save=lambda done: report_passages.write_cache(cache_path, done))
    report_passages.write_cache(cache_path, cache)
    print(f"Passages for {len(cache['entries'])} editions and series saved to {cache_path}")
    if search:
        for line in spend(calls, search.usage):
            print(line)


def spend(calls, usage):
    """What the searches cost, keeping apart what a provider reported from what is priced here.

    The gateway reports dollars. Without it Cohere reports search units and OpenAI tokens, which are priced here
    (an estimate from reported usage). A rerank that reported no units is priced by its tokens, or at the most it can
    have cost; an embedding that reported no tokens has no cost at all."""
    lines = [f"{usage['searches']} searches, {usage['reranked']} reranked (the rest had no passage about the series)"]
    for kind, label in (("rerank", "Rerank"), ("embedding", "Embedding")):
        made = [c for c in calls if c["kind"] == kind]
        sources = {source: [c["cost_usd"] for c in made if c["cost_source"] == source]
                   for source in ("gateway", "estimate", None)}
        parts = [f"{len(made)} calls"]
        if sources["gateway"]:
            parts.append(f"${sum(sources['gateway']):.4f} reported by the gateway")
        if sources["estimate"]:
            reported = (f"{usage['search_units']} search units Cohere reported" if kind == "rerank"
                        else "tokens OpenAI reported")
            if kind == "rerank" and usage["unreported_units"]:
                reported += (f" and {usage['unreported_units']} calls it reported none for (priced by their tokens, or at "
                             "the most they can cost)")
            parts.append(f"${sum(sources['estimate']):.6f} priced from {reported}")
        if sources[None]:
            parts.append(f"{len(sources[None])} calls reported no usage, so their cost is unknown")
        lines.append(f"{label}: " + ", ".join(parts))
    return lines


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=ROOT / "data/eia.sqlite3", help="archive to rebuild in")
    parser.add_argument("--files", type=Path, help="also write the forecast data files into this new folder")
    parser.add_argument("--passages", type=Path, help="cache of report passages the files list (see --find-passages)")
    parser.add_argument("--built-at", help="build time the index states (default: now, UTC)")
    parser.add_argument("--check", type=Path, help="only check a folder of forecast data files")
    parser.add_argument("--find-passages", type=Path, metavar="CACHE",
                        help="only find each edition's report passages, reusing and updating this cache")
    parser.add_argument("--series", choices=[one.code for one in TRACKED],
                        help="with --find-passages: this series alone (default: the Explorer's six)")
    parser.add_argument("--paid", action="store_true", help="with --find-passages: make the paid searches")
    parser.add_argument("--index-archive", type=Path,
                        help="with --find-passages or --passages: the archive whose search index to use (default: --db's)")
    args = parser.parse_args(argv)
    if args.check:
        if problems := check_files(args.check):
            sys.exit("\n".join(problems))
        print(f"{args.check}: the forecast data files pass their check")
        return
    if not args.db.is_file():
        sys.exit(f"No archive at {args.db}")
    if args.passages and not args.passages.is_file():
        sys.exit(f"No passages cache at {args.passages}: find them first with --find-passages")
    if args.find_passages:
        with closing(open_corpus(args.db)) as db:  # read only: the table is not rebuilt
            find_report_passages(db, archive_index(args.index_archive or args.db), args.find_passages, paid=args.paid,
                                 series=[one for one in TRACKED if one.code == args.series] or SERIES)
        return
    with closing(sqlite3.connect(args.db)) as db:
        if schema_version(db) != SCHEMA_VERSION:
            sys.exit(f"{args.db} is at schema {schema_version(db)}, not {SCHEMA_VERSION}: migrate it first")
        report = build_forecast_values(db)
        if args.files:
            built_at = args.built_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            cache = report_passages.read_cache(args.passages) if args.passages else {}
            texts = {}
            if cache.get("entries"):
                with open_catalog(archive_index(args.index_archive or args.db).keywords) as (_, catalog):
                    texts = report_passages.report_texts(catalog, cache)
            write_files(db, args.files, built_at=built_at, passages=report_passages.edition_passages(cache),
                        reports=report_passages.report_links(cache), texts=texts)
    editions = report["editions"] or ["-"]
    print(f"{report['rows']} values from {len(report['editions'])} editions ({editions[0]} to {editions[-1]})")
    for edition, code in report["missing"]:
        print(f"Missing: {code} in the {edition} edition")
    if args.files:
        print(f"Forecast data files written to {args.files}")


if __name__ == "__main__":
    main()
