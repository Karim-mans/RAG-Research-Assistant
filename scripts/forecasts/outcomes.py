"""What actually happened for each series and target period, read from the forecast values table.

The latest outcome is the value in the newest edition that records the period as history (the default), newest
by the fixed order of release date, then edition month. The first-reported outcome is the value in the earliest
edition month that did: a re-issued edition keeps the place of its original, which came out first. The archive
keeps one workbook per edition, so its value is the re-issue's. Only STEO history counts: a period no edition
has recorded has no outcome, and latest observations from EIA's data API are never read here.
"""

from .steo import one_per_edition, steo_workbooks


def edition_ranks(db):
    """Each edition's place in the fixed order (release date, then edition month), oldest first."""
    return {w["edition"]: n for n, w in enumerate(one_per_edition(steo_workbooks(db)))}


def outcomes(db):
    """Per series and target period recorded as history in some edition: its latest and first-reported outcome,
    each with the edition, value and cell it comes from. A blank cell has no row in forecast_values, so an edition
    that leaves a month blank is passed over, never read as zero."""
    ranks = edition_ranks(db)
    found = {}
    for series_id, edition, period, value, snapshot_id, file_name, sheet, cell in db.execute(
            "SELECT series_id, edition, target_period, value, snapshot_id, file_name, sheet, cell "
            "FROM forecast_values WHERE kind = 'history'"):
        if edition not in ranks:
            raise ValueError(f"forecast_values holds the {edition} edition, which has no workbook in the archive: "
                             "rebuild the table")
        recorded = {"edition": edition, "value": value, "snapshot_id": snapshot_id, "file_name": file_name,
                    "sheet": sheet, "cell": cell}
        outcome = found.setdefault((series_id, period), {"series_id": series_id, "target_period": period,
                                                         "latest": recorded, "first_reported": recorded})
        if ranks[edition] > ranks[outcome["latest"]["edition"]]:
            outcome["latest"] = recorded
        if edition < outcome["first_reported"]["edition"]:  # YYYY-MM, so text order is month order
            outcome["first_reported"] = recorded
    return [found[key] for key in sorted(found)]
