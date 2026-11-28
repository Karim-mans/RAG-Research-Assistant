"""Search the report or workbook belonging to each requested EIA outlook edition."""

from contextlib import closing
import json
import sqlite3
from urllib.parse import urlsplit

import bm25s

from scripts.retrieval.keyword import TOKEN_OPTIONS, keyword_hits
from .releases import requested_months


def edition_snapshots(db, archive, filters, months, section):
    # The collector records the edition separately from the forecast period and publication day.
    with closing(sqlite3.connect(archive.resolve().as_uri() + "?mode=ro", uri=True)) as source:
        # An archive without registered STEO files (or with no registry) predates the asset registry.
        has_registry = source.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='source_assets'").fetchone()
        has_registry = has_registry and source.execute(
            "SELECT 1 FROM source_assets WHERE source_id='eia_steo' LIMIT 1").fetchone()
        assets = {}
        if has_registry:
            for month, kind, url, released in source.execute(
                """SELECT DISTINCT metadata_json->>'$.edition', kind, url, metadata_json->>'$.released_on'
                   FROM source_assets WHERE source_id='eia_steo' AND kind IN ('report', 'workbook')
                   AND metadata_json->>'$.edition' IN (SELECT value FROM json_each(?))""",
                (json.dumps(months),),
            ):
                assets.setdefault((url, released), []).append((month, kind))

    sql = """SELECT r.snapshot_id, r.published_on, json_extract(p.metadata, '$.canonical_url')
             FROM releases r JOIN passages p ON p.position =
                (SELECT MIN(position) FROM passages WHERE snapshot_id=r.snapshot_id)
             WHERE r.source_id='eia_steo' AND r.snapshot_id IN (SELECT value FROM json_each(?))
             ORDER BY r.snapshot_id DESC"""
    editions = {month: {} for month in months}
    wanted_kind = "report" if section == "overview" else section
    for snapshot, published, url in db.execute(sql, (json.dumps(filters.snapshot_ids(db)),)):
        if has_registry:
            entries = assets.get((url, published), ())
        else:
            # Archives built before the asset manifest retain the publisher's release date.
            path = urlsplit(url).path.lower()
            kind = {"pdf": "report", "xlsx": "workbook"}.get(path.rsplit(".", 1)[-1])
            entries = [((published or "")[:7], kind)]
        for month, kind in entries:
            if month in editions and kind and (not wanted_kind or kind == wanted_kind):
                editions[month].setdefault(url, snapshot)
    return editions


def overview_table(db, snapshots):
    """The headline indicators table of an edition: its extracted table passages, or the page text if none.

    The table is found by its title on the page, so an edition with a different layout still matches.
    """
    pages = db.execute("""SELECT id, text, metadata FROM passages
          WHERE snapshot_id IN (SELECT value FROM json_each(?))
            AND instr(lower(text), 'u.s. energy market indicators') > 0
          ORDER BY position LIMIT 2""", (json.dumps(snapshots),)).fetchall()
    tables = []
    for _, _, metadata in pages:
        meta = json.loads(metadata)
        if meta.get("evidence_type") == "pdf_text":
            tables += db.execute("""SELECT id, text, metadata FROM passages WHERE snapshot_id = ?
                  AND json_extract(metadata, '$.evidence_type') = 'pdf_table'
                  AND json_extract(metadata, '$.pdf_page') = ? ORDER BY position""",
                                 (meta["snapshot_id"], meta["pdf_page"])).fetchall()
    return tables or pages


def search_steo_editions(model, db, archive, filters, months, query, section=None):
    months = requested_months(months)
    tokens = bm25s.tokenize(query, return_ids=False, **TOKEN_OPTIONS)[0]
    found, gaps = {}, []
    for month, assets in edition_snapshots(db, archive, filters, months, section).items():
        snapshots = list(assets.values())
        if not snapshots:
            gaps.append(f"{month}: no matching title or edition for the requested files")
            continue
        rows = overview_table(db, snapshots) if section == "overview" else []
        if not any(json.loads(meta).get("evidence_type") == "pdf_table" for _, _, meta in rows):
            # Without the extracted table, add prose leads from the same edition.
            hits = keyword_hits(model, db, tokens, 3 if rows else 2, snapshots)
            rows.extend((hit.id, hit.text, hit.metadata) for hit in hits)
        if not rows:
            gaps.append(f"{month}: indexed edition found, but no matching passages for this query")
        for key, text, metadata in rows:
            meta = json.loads(metadata) if isinstance(metadata, str) else metadata
            if not meta.get("evidence_type") and urlsplit(meta["canonical_url"]).path.lower().endswith(".xlsx"):
                meta = {**meta, "evidence_type": "workbook"}
            ref = f"P{meta['snapshot_id']}.{key.rsplit(':', 1)[-1]}"
            found[ref] = {**meta, "text": text, "release_family": "short_term_energy_outlook", "reference_period": month}
    return found, ", ".join(gaps)
