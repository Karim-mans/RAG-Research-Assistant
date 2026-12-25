"""Check a real archive before a paid pass: replay each development day and say what its list and searches would hold.

    python -m evals.briefing.audit ARCHIVE [--corpus PATH]

Free: it reads the archive and its passage corpus (the one beside it by default), calls nothing and writes nothing.
Each day is replayed as the test does it, by the test's own rules (copies.py, replay.py), once with every publisher the
archive holds ("archive") and once with the nightly run's ("production"). For each it says:

    offered     documents the day's list offers, and any of them that the day's searches cannot find (must be none)
    searchable  documents a search limited to the day finds, and any the leak check would report (must be none)
    kept out    documents the test keeps from the day's searches because no reader had them, by publisher and reason
    required    required stories that no document of the list holds, with the rule that left their document out. One the
                reference list calls held will count as a miss, unless its document's date is unknown, which is "not
                evaluable"

Then, for the whole archive, documents whose own title or address names a later day than the date they carry. It exits
with status 1 if anything that must be none is not. It reads the development days alone (reference.load_development).
"""

import argparse
from collections import Counter
from contextlib import closing
from datetime import date
from pathlib import Path
import re
import sqlite3
import sys

from scripts.retrieval.corpus import SearchFilters, corpus_path

from . import causes, copies, reference, replay, run


def read_only(path):
    return closing(sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True))


def reasons(dated, snapshots, day):
    """How many of the snapshots were not available by the day, by publisher and first reason, days masked."""
    found = Counter()
    for snapshot in snapshots:
        if why := copies.problems(dated, snapshot, day):
            source, = dated.execute("SELECT source_id FROM document_metadata WHERE snapshot_id = ?",
                                    (snapshot,)).fetchone()
            found[source, re.sub(r"\d{4}-\d\d-\d\d", "DATE", why[0])] += 1
    return found


def told(counts):
    return "; ".join(f"{count} {source}: {why}" for (source, why), count in counts.most_common()) or "none"


def audit_day(entry, kind, sources, db, dated, corpus):
    """Print one day as one kind of run sees it. Returns how many documents break a rule that must hold."""
    day = date.fromisoformat(entry["cutoff"])
    listing = replay.replay_list(db, corpus, day, sources, version="audit")
    filters = copies.DayFilters.of(
        SearchFilters(published_through=entry["cutoff"]),
        stand_ins=tuple(tuple(pair) for pair in listing["stand_ins"]), later=frozenset(listing["later_copies"]))
    with read_only(corpus) as passages:
        searchable = set(filters.snapshot_ids(passages))
    offered = {item["snapshot_id"]: item["document_id"] for item in listing["documents"]}
    lost, leaks = sorted(set(offered) - searchable), reasons(dated, searchable, day)
    unfound = ", ".join(f"{offered[each]} (snapshot {each})" for each in lost) or "none"
    print(f"{entry['cutoff']} {kind}")
    print(f"  offered     {len(offered)}; not findable by its searches: {unfound}")
    print(f"  searchable  {len(searchable)}; the leak check would report: {told(leaks)}")
    print(f"  kept out    {told(reasons(dated, listing['later_copies'], day))}")
    held = set(offered.values())
    left = {item["document_id"]: item["rule"] for item in listing["left_out"] if item.get("document_id")}
    for story in entry["items"]:
        documents = causes.evidence_documents(story)
        if story["required"] and held.isdisjoint(documents):
            why = ", ".join(f"{each}: {left.get(each, 'not among the documents of the day')}" for each in documents)
            print(f"  required    {story['id']} not offered (held by the archive: {story['evidence']['held']}, level "
                  f"{run.entry_level(story, dated, day)}); {why or 'its source is not collected'}")
    return len(lost) + sum(leaks.values())


def later_than_their_date(db):
    """Documents whose title or address names a later day (month_day_year) than the date they carry."""
    for snapshot, title, url, published in db.execute(
            "SELECT snapshot_id, title, canonical_url, published_on FROM document_metadata "
            "WHERE published_on IS NOT NULL ORDER BY snapshot_id"):
        named = [f"{year}-{month}-{day}" for text in (title or "", url or "")
                 for month, day, year in re.findall(r"(?<!\d)(\d{2})[_-](\d{2})[_-](20\d{2})(?!\d)", text)]
        if any(each > published for each in named):
            yield snapshot, published, title, url


def audit(archive, corpus):
    """Print the check of every development day. Returns how many documents break a rule that must hold."""
    days, version = reference.load_development()
    sources = {"archive": run.archive_sources(archive), "production": set(run.NIGHTLY)}
    print(f"Development days, version {version['version']}; {len(days)} days. Archive {archive}, passages {corpus}.")
    with read_only(archive) as db, closing(copies.dated_copies(db)) as dated:
        broken = sum(audit_day(entry, kind, sources[kind], db, dated, corpus) for entry in days
                     for kind in run.RUN_KINDS)
        print("Documents whose title or address names a later day than their own date:")
        for row in later_than_their_date(db):
            print("  ", *row)
    print(f"{broken} documents break a rule that must hold." if broken else "Every rule that must hold does.")
    return broken


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m evals.briefing.audit", description=__doc__.split("\n")[0])
    parser.add_argument("archive", type=Path, help="the archive a paid pass would read")
    parser.add_argument("--corpus", type=Path, help="its passage corpus (default: the one beside it)")
    args = parser.parse_args(argv)
    corpus = args.corpus or corpus_path(args.archive)
    try:
        run.recent_archive(args.archive)
        if not corpus.is_file():
            raise run.Refused(f"there is no passage corpus at {corpus}")
    except run.Refused as refused:
        print(f"Not checked: {refused}.")
        return 2
    return 1 if audit(args.archive, corpus) else 0


if __name__ == "__main__":
    sys.exit(main())
