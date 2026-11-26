"""Fetch citable opening passages for named monthly releases."""

import json
import re

from .cpi import BLS_HEADING, CPI_FAMILY, MONTHS, ONS_HEADING, month_key


_OPENINGS = """
    FROM releases r
    JOIN passages p ON p.position = (SELECT MIN(position) FROM passages WHERE snapshot_id = r.snapshot_id)
    WHERE r.source_id = ? AND r.snapshot_id IN (SELECT value FROM json_each(?))
"""
_CPI_HEADINGS = {"bls": BLS_HEADING, "ons": ONS_HEADING}


def requested_months(months):
    months = list(dict.fromkeys(months))
    if not 1 <= len(months) <= 6 or any(not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", m) for m in months):
        raise ValueError("Request one to six reference months as YYYY-MM.")
    return months


def release_openings(db, filters, title_contains, months, *, release_family=None):
    """Prefer the indexed reporting period; use publisher titles for untagged releases."""
    months = requested_months(months)
    phrase = (title_contains or "").strip()
    if not filters.source_id or not (phrase or release_family):
        raise ValueError("Specify a publisher and either a release family or a title phrase.")
    if release_family and (release_family != CPI_FAMILY or filters.source_id not in _CPI_HEADINGS):
        raise ValueError("The consumer_price_index release family is available for BLS and ONS.")

    by_month = {month: {} for month in months}
    params = (filters.source_id, json.dumps(filters.snapshot_ids(db)))
    tagged = "reference_period" in {row[1] for row in db.execute("PRAGMA table_info(releases)")}

    def add(month, row):
        key, text, metadata = row
        meta = json.loads(metadata)
        if release_family:
            meta.update(release_family=release_family, reference_period=month)
        ref = f"P{meta['snapshot_id']}.{key.rsplit(':', 1)[-1]}"
        by_month[month].setdefault(meta["canonical_url"], (ref, {**meta, "text": text}))

    if release_family and tagged:
        sql = "SELECT r.reference_period, p.id, p.text, p.metadata " + _OPENINGS + """
            AND r.release_family = ? AND r.reference_period IN (SELECT value FROM json_each(?))
            ORDER BY r.snapshot_id DESC"""
        for month, *row in db.execute(sql, (*params, release_family, json.dumps(months))):
            add(month, row)

    missing = [m for m in months if not by_month[m]]
    if missing:
        labels = {m: f"{MONTHS[int(m[5:]) - 1]} {m[:4]}" for m in missing}
        # An explicitly tagged record must never be reclassified by a title match.
        sql = "SELECT p.id, p.text, p.metadata " + _OPENINGS
        if release_family and tagged:
            sql += " AND r.release_family IS NULL AND r.reference_period IS NULL"
        sql += " AND instr(lower(json_extract(p.metadata, '$.title')), lower(?)) > 0 ORDER BY r.snapshot_id DESC"
        for row in db.execute(sql, (*params, phrase if not release_family else "")):
            title = json.loads(row[2])["title"]
            if release_family:
                match = _CPI_HEADINGS[filters.source_id].fullmatch(title)
                if match and (month := month_key(match)) in labels:
                    add(month, row)
            else:
                for month, label in labels.items():
                    if re.search(r"\b" + re.escape(label) + r"\b", title, re.I):
                        add(month, row)

    found, gaps = {}, []
    for month, matches in by_month.items():
        if filters.source_id == "ons":
            # A corrected ONS bulletin and its /previous/vN editions share a release URL.
            matches = {url: item for url, item in matches.items()
                       if "/previous/" not in url or url.partition("/previous/")[0] not in matches}
        if len(matches) == 1:
            ref, passage = next(iter(matches.values()))
            found[ref] = passage
        else:
            gaps.append(f"{month}: " + ("several titles matched; narrow the lookup" if matches else "no matching title or edition"))
    return found, ", ".join(gaps)
