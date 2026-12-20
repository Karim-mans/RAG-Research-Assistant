"""Publication dates for downloaded files that carry none of their own.

Without a date a file is left out of every search with a publication-date cutoff. A wrong early date is worse: it
lets a cutoff see a document published later. So an undated file takes the best evidence it has, in this order:

1. A date the document states. An Ofgem summary letter is dated ("Date: 1 July 2026"); a republished letter carries
   its own later date. An Ofgem rates workbook's version log dates each version; its latest is the release.
2. The date the collector recorded with the file: the date of the announcement page it was linked from.
3. A file the collector found after its announcement, or a replacement at the same URL (recorded with announced_on
   instead of published_on): the day it was collected, since it may not have been public on announcement day.
4. For a file registered before the collector recorded one, the date of the saved announcement of its cap period.
5. A BLS or ONS series download, rewritten every month and holding values up to the day it was collected: that day.

Otherwise the file stays undated. The upload folder in an Ofgem file's URL (/sites/default/files/2026-06/) is not
used: a letter dated 27 May and its republication dated 1 July sit in the same June folder.
"""

import json
import re

from .cpi import MONTHS

# Publishers whose documents carry the day the collector found new values, not a publisher's date.
DATED_BY_COLLECTION = frozenset({"boe_database"})
# The registry kind of the BLS and ONS whole-series downloads.
SERIES_KIND = "index_series"
# The date line of an Ofgem letter to market participants, with or without a comma before the year. It starts a line,
# so a date in the body ("Effective Date: 1 October 2026") is not taken for the letter's.
LETTER_DATE = re.compile(rf"^Date:\s*(\d{{1,2}})\s+({'|'.join(MONTHS)}),?\s+(\d{{4}})\b", re.MULTILINE)
# A row of an Ofgem workbook's version log, as the export reads cells: "B=v1.30 | C=2026-05-27 00:00:00 | D=...".
VERSION_ROW = re.compile(r"^B=v\d+(?:\.\d+)* \| C=(\d{4}-\d{2}-\d{2})\b")


def file_date(doc, dates):
    """The date an undated file takes (YYYY-MM-DD), or None. `dates` is file_dates(db) for the same archive."""
    return stated_date(doc) or dates.get(doc["metadata"].get("source_sha256"))


def publisher_date(doc):
    """The day the publisher gives a document (YYYY-MM-DD), on the page it was published on or in its own text, or None:
    never one the export worked out later from its cap period or from when it was collected (steps 3 to 5 above)."""
    if doc.get("source") in DATED_BY_COLLECTION:
        return None
    return doc.get("published_on") or stated_date(doc)


def stated_date(doc):
    """The publication date an Ofgem file states: a letter's date line, or the latest version in a workbook's log."""
    if doc.get("source") != "ofgem":
        return None
    paragraphs = doc.get("paragraphs") or []
    for text in paragraphs:
        if match := LETTER_DATE.search(text):
            day, month, year = match.groups()
            return f"{year}-{MONTHS.index(month) + 1:02d}-{int(day):02d}"
    versions = [match[1] for text in paragraphs if (match := VERSION_ROW.match(text))]
    return max(versions, default=None)


def file_dates(db):
    """{file digest: YYYY-MM-DD} from the file registry: steps 2 to 5 above."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='source_assets'").fetchone():
        return {}
    rows = db.execute("SELECT source_id, kind, sha256, retrieved_at, metadata_json FROM source_assets").fetchall()
    return {**collection_days(rows), **cap_file_dates(db, rows)}


def collection_days(rows):
    """A BLS or ONS series download: the day it was collected."""
    return {digest: retrieved_at[:10] for _, kind, digest, retrieved_at, _ in rows if kind == SERIES_KIND}


def cap_file_dates(db, rows):
    """An Ofgem cap file: the date the collector recorded, else the day a late file was collected, else its cap
    period's announcement."""
    # The earliest date of each cap period's announcement, by the period's first day.
    announced = dict(db.execute("""
        SELECT document_json->>'$.effective_from', MIN(document_json->>'$.published_on') FROM snapshots
        WHERE document_json->>'$.source' = 'ofgem' AND document_json->>'$.metadata.document_type' = 'cap_announcement'
          AND document_json->>'$.published_on' IS NOT NULL
        GROUP BY 1"""))
    dates = {}
    for source, _, digest, retrieved_at, metadata in rows:
        metadata = json.loads(metadata)
        if source != "ofgem":
            continue
        if day := metadata.get("published_on"):
            dates[digest] = day
        elif metadata.get("announced_on"):
            # The same bytes registered elsewhere with a recorded date keep that date.
            dates.setdefault(digest, retrieved_at[:10])
        elif day := announced.get(metadata.get("effective_from")):
            dates.setdefault(digest, day)
    return dates
