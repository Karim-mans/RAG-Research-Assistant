""""New today" cards: the documents the latest successful daily run brought in, grouped by publisher.

A document is new in the latest successful run if its first snapshot was saved after the previous successful run
ended and before the latest one ended. That covers what the run itself collected and what the Mac added since the
previous run (STEO, Ofgem), since those are first served by the latest run; the first successful run ever counts
only what it collected itself, not the archive it started from. Documents a failed run collected are
first served by the next successful run, so they appear with it and never with the failed run. A revised snapshot
of an older document is not new. Each card has the title, publication date and link, plus the stored summary for
EIA news; publishers left out of the public index never appear, since the file is public, and nor do sources the
registry marks "searched": false (BEA's PCE table), whose saved files are figures for the pages, not documents.
"""

from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3

from scripts.indexing.summaries import current_summaries
from scripts.sources.registry import REGISTRY, public_publishers, sources, unsearched_publishers

SUMMARIZED = ("eia_news",)


def successful_runs(records):
    """The successful daily run records in a folder, oldest first."""
    runs = [json.loads(path.read_text()) for path in Path(records).glob("*.json")]
    # A partial run served its index too: only a source, the Explorer files or an explanation failed.
    return sorted((run for run in runs if run.get("status") in ("succeeded", "partial")), key=lambda run: run["started_at"])


def new_documents(db, after, until):
    """The latest snapshot of each document whose first snapshot was saved in (after, until]."""
    rows = db.execute("""
        SELECT s.id, s.url, first.retrieved_at AS first_at,
               s.document_json ->> '$.source' AS source_id, s.document_json ->> '$.title' AS title,
               s.document_json ->> '$.published_on' AS published_on
        FROM snapshots AS s
        JOIN (SELECT document_json ->> '$.metadata.document_id' AS document_id, min(id) AS first_id,
                     max(id) AS latest_id FROM snapshots GROUP BY 1) AS ids ON s.id = ids.latest_id
        JOIN snapshots AS first ON first.id = ids.first_id""").fetchall()
    # Stamps are compared as times, since collectors and the run write them with different precision.
    return [row for row in rows if after < datetime.fromisoformat(row["first_at"]) <= until]


def new_today_cards(archive, records, *, registry=REGISTRY):
    """The new-today cards for the latest successful run, or no cards if no run has succeeded yet."""
    runs = successful_runs(records)
    if not runs:
        return {"run": None, "day": None, "publishers": []}
    latest = runs[-1]
    after = datetime.fromisoformat(runs[-2]["ended_at"] if len(runs) > 1 else latest["started_at"])
    entries = {entry["id"]: entry for entry in sources(registry)}
    public = public_publishers(registry) - unsearched_publishers(registry)
    with closing(sqlite3.connect(f"file:{Path(archive).resolve()}?mode=ro", uri=True)) as db:  # never creates or writes
        db.row_factory = sqlite3.Row
        rows = new_documents(db, after, datetime.fromisoformat(latest["ended_at"]))
        summaries = current_summaries(db)
    groups = {}
    for row in sorted(rows, key=lambda row: (row["published_on"] or "", row["title"]), reverse=True):
        if row["source_id"] not in public:
            continue
        card = {"title": row["title"], "published_on": row["published_on"], "url": row["url"]}
        if row["source_id"] in SUMMARIZED and row["id"] in summaries:
            card["summary"] = summaries[row["id"]]
        groups.setdefault(row["source_id"], []).append(card)
    return {"run": latest["version"], "day": latest["day"],
            "publishers": [{"source_id": source, "publisher": entries[source]["publisher"],
                            "credit": entries[source]["credit"], "documents": groups[source]}
                           for source in sorted(groups, key=lambda source: entries[source]["publisher"])]}


def write_new_today(archive, records, out, *, registry=REGISTRY):
    """Write the cards file, replacing any earlier one in a single rename so a reader never sees half a file."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    partial = out.with_name(f".{out.name}.partial")
    partial.write_text(json.dumps(new_today_cards(archive, records, registry=registry), indent=2, ensure_ascii=False))
    partial.replace(out)
    return out
