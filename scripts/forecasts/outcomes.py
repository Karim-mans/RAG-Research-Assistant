"""What actually happened for each series and target period, read from the forecast values table.

The latest outcome is the value in the newest edition that records the period as history (the default), newest
by publication chronology (release date, then reference month). The first-reported outcome is the value in the
earliest edition, by edition chronology, that did: a re-issued edition keeps the place of its original, which
came out first. The archive keeps one workbook per edition, so first reported means the kept copy of that
earliest edition: after a re-issue it is the re-issue's value, not necessarily what was originally published.
Only STEO history counts: a period no edition has recorded has no outcome, and latest observations from EIA's
data API are never read here.
"""

from .steo import edition_chronology, publication_chronology


def positions(order):
    """Each edition's place in an order of editions, so two editions compare by where they sit in it."""
    return {edition: n for n, edition in enumerate(order)}


def outcomes(db, only_series=None, only_period=None):
    """Per series and target period recorded as history in some edition: its latest and first-reported outcome,
    each with the edition, value and cell it comes from. A blank cell has no row in forecast_values, so an edition
    that leaves a month blank is passed over, never read as zero. Given a series and a target period, only that
    one's rows are read."""
    published, issued = positions(publication_chronology(db)), positions(edition_chronology(db))
    found = {}
    only = only_series is not None and only_period is not None
    for series_id, edition, period, value, snapshot_id, file_name, sheet, cell in db.execute(
            "SELECT series_id, edition, target_period, value, snapshot_id, file_name, sheet, cell "
            "FROM forecast_values WHERE kind = 'history'"
            + (" AND series_id = ? AND target_period = ?" if only else ""), (only_series, only_period) if only else ()):
        if edition not in published:
            raise ValueError(f"forecast_values holds the {edition} edition, which has no workbook in the archive: "
                             "rebuild the table")
        recorded = {"edition": edition, "value": value, "snapshot_id": snapshot_id, "file_name": file_name,
                    "sheet": sheet, "cell": cell}
        outcome = found.setdefault((series_id, period), {"series_id": series_id, "target_period": period,
                                                         "latest": recorded, "first_reported": recorded})
        if published[edition] > published[outcome["latest"]["edition"]]:
            outcome["latest"] = recorded
        if issued[edition] < issued[outcome["first_reported"]["edition"]]:
            outcome["first_reported"] = recorded
    return [found[key] for key in sorted(found)]
