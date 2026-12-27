"""Write the Compare forecasters view's file (forecasters.json) from the archive: each forecaster's yearly prices, edition
by edition, and the real yearly prices. docs/forecast-files.md describes it. No model is involved and nothing is
calculated here but EIA's yearly averages, which the Explorer already shows (scripts/forecasts/changes.py)."""

from itertools import groupby

from scripts.forecasts.changes import yearly_figures
from scripts.forecasts.file_format import dump
from scripts.forecasts.steo import NAMES, one_per_edition, reissued_editions, steo_workbooks

from .file_format import FILE, FORMAT, problems
from .registry import FORECASTERS, PRICES

EIA = "eia_steo"


def write_forecasters(db, out, entered=()):
    """Write the file, or none when the archive holds no figure of any forecaster. Returns whether it was written."""
    data = forecasters_file(db, entered)
    if data is None:
        return False
    if found := problems(data):
        raise ValueError("; ".join(found[:5]))
    (out / FILE).write_text(dump(data), encoding="utf-8")
    return True


def forecasters_file(db, entered=()):
    """The file's content. `entered` holds figures entered by hand, as dicts of the table's columns."""
    cursor = db.execute("SELECT * FROM forecaster_figures")
    columns = [column[0] for column in cursor.description]
    collected = [*(dict(zip(columns, row, strict=True)) for row in cursor), *entered]
    outlook = _outlook(db)
    read_on = dict(db.execute("SELECT source_id, through_date FROM source_refresh_state"))
    prices = []
    for price in PRICES:
        listed = []
        for forecaster in (f for f in FORECASTERS if f.price == price.id):
            own = [f for f in collected if (f["source_id"], f["series_id"]) == (forecaster.source, forecaster.series)]
            editions = outlook[forecaster.series]["editions"] if forecaster.source == EIA else _editions(own)
            if any(edition["figures"] for edition in editions):
                listed.append({
                    "series_id": forecaster.series, "name": forecaster.name, "publication": forecaster.publication,
                    "counted": forecaster.counted, "note": forecaster.note,
                    # A source entered by hand was last read when its figures were.
                    "read_on": read_on.get(forecaster.source) or max((f["retrieved_at"][:10] for f in own), default=None),
                    "editions": editions})
        years = {f["year"] for each in listed for edition in each["editions"] for f in edition["figures"]}
        real = [year for year in outlook[price.outcome]["real"] if year["year"] in years]
        prices.append({"id": price.id, "label": price.label, "unit": price.unit,
                       "real": {"series_id": price.outcome, "years": real}, "forecasters": listed})
    return {"format": FORMAT, "prices": prices} if any(price["forecasters"] for price in prices) else None


def _editions(rows):
    """One forecaster's collected figures by edition. A copy collected after the year was over is left out: by then
    the price was known."""
    editions = []
    for edition, held in groupby(sorted(rows, key=lambda f: (f["edition"], f["target_year"], f["copy"])),
                                 key=lambda f: f["edition"]):
        held = list(held)
        editions.append({
            "edition": edition, "name": held[0]["edition_name"], "published_on": held[0]["published_on"], "url": held[0]["url"],
            "figures": [{"year": f["target_year"], "value": f["value"], "locator": f["locator"],
                         "available_from": f["available_from"],
                         **({"corrected": True} if f["copy"] > 1 else {}),
                         **({} if f["contributors"] is None else {"contributors": f["contributors"]})}
                        for f in held if f["available_from"] <= f"{f['target_year']}-12-31"]})
    return editions


def _outlook(db):
    """{series: its editions, and the real price of each year} of EIA's outlook, from the yearly averages the Explorer
    shows. A year with all twelve months recorded is what happened, so it is a real price and no forecast."""
    workbooks = {w["edition"]: w for w in one_per_edition(steo_workbooks(db))}
    # The values are rebuilt whole or not at all, so after a workbook that could not be read they are still those of the
    # workbooks before it: older than the days and links here would say.
    read = set(db.execute("SELECT DISTINCT edition, snapshot_id FROM forecast_values"))
    if read != {(edition, workbook["snapshot_id"]) for edition, workbook in workbooks.items()}:
        raise ValueError("the saved values of EIA's outlook are not those of the workbooks the archive holds")
    reissued = reissued_editions(db)
    series = {price.outcome for price in PRICES}
    found = {each: {"editions": [], "real": []} for each in series}
    figures = [f for f in yearly_figures(db) if f["series_id"] in series and f["complete"]]
    for each, held in groupby(sorted(figures, key=lambda f: (f["series_id"], f["edition"], f["year"])),
                              key=lambda f: f["series_id"]):
        by_edition = {edition: list(years) for edition, years in groupby(held, key=lambda f: f["edition"])}
        for edition, years in by_edition.items():
            workbook = workbooks[edition]
            found[each]["editions"].append({
                "edition": edition, "name": f"{NAMES[int(edition[5:]) - 1]} {edition[:4]}",
                "published_on": workbook["released_on"], "url": workbook["url"],
                **({"reissued": True} if edition in reissued else {}),
                "figures": [{"year": f["year"], "value": f["value"], "locator": _cells(f["cells"]),
                             "available_from": workbook["released_on"], "recorded_months": f["history_months"]}
                            for f in years if f["history_months"] < 12 and workbook["released_on"] <= f"{f['year']}-12-31"]})
        # The edition that came out last has the latest corrections. It alone says what is recorded: a month it lacks
        # is not looked for in an earlier one.
        newest = max(workbooks.values(), key=lambda w: (w["released_on"], w["edition"]))
        found[each]["real"] = [{"year": f["year"], "value": f["value"], "edition": newest["edition"],
                                "published_on": newest["released_on"], "url": newest["url"]}
                               for f in by_edition.get(newest["edition"], ()) if f["history_months"] == 12]
    return found


def _cells(cells):
    return f"{cells[0]['sheet']}!{cells[0]['cell']}:{cells[-1]['cell']}, averaged"
