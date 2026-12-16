"""Publication dates for downloaded files that carry none of their own.

An Ofgem price cap file (cap tables, rate models, summaries of changes) is published with the announcement of its
cap period and takes that announcement's date, unless it was uploaded in a later month (a revised summary): it was
not there on the announcement day, so it takes the last day of its upload month, the earliest date it surely existed.
A BLS or ONS series download is rewritten every month and holds values up to the day it was collected, so it takes
its collection day. Without a date a file is left out of every search with a publication-date cutoff.
"""

import calendar
import json
import re

# The registry kind of the BLS and ONS whole-series downloads.
SERIES = "index_series"
# Ofgem files sit in a folder named for the month they were uploaded: /sites/default/files/2026-08/...
UPLOAD_MONTH = re.compile(r"/sites/default/files/(\d{4})-(\d{2})/")


def file_dates(db):
    """{file digest: YYYY-MM-DD} for registered files that can be dated this way."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='source_assets'").fetchone():
        return {}
    # The earliest date of each cap period's announcement, by the period's first day.
    announced = dict(db.execute("""
        SELECT document_json->>'$.effective_from', MIN(document_json->>'$.published_on') FROM snapshots
        WHERE document_json->>'$.source' = 'ofgem' AND document_json->>'$.metadata.document_type' = 'cap_announcement'
          AND document_json->>'$.published_on' IS NOT NULL
        GROUP BY 1"""))
    dates = {}
    for source, kind, url, digest, retrieved_at, metadata in db.execute(
            "SELECT source_id, kind, url, sha256, retrieved_at, metadata_json FROM source_assets"):
        if source == "ofgem" and (day := announced.get(json.loads(metadata).get("effective_from"))):
            uploaded = uploaded_by(url)
            dates[digest] = uploaded if uploaded and uploaded[:7] > day[:7] else day
        elif kind == SERIES:
            dates[digest] = retrieved_at[:10]
    return dates


def uploaded_by(url):
    """The last day of the month in an Ofgem file's upload folder (YYYY-MM-DD), or None without one."""
    if match := UPLOAD_MONTH.search(url):
        year, month = int(match[1]), int(match[2])
        return f"{year:04d}-{month:02d}-{calendar.monthrange(year, month)[1]:02d}"
    return None
