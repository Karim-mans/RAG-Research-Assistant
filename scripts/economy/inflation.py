"""Write the Inflation page's file (inflation.json) from the archive: one part per country, each with the official
figures so far and, where the archive has them, others' forecasts. Format: docs/forecast-files.md.

Every number carries where it came from: a month's figure the bulletin that released it, a forecast its row in the
publisher's file or its cells in EIA's workbook. What the archive does not hold is null, never filled in. The US sources
give price indexes, so the yearly rates are worked out here, always from two months of one source and one edition.
"""

import json

from scripts.deploy.permitted import INFLATION as FILE
from scripts.economy import accuracy, fed_projections
from scripts.economy.forecast_rules import RULES
from scripts.forecasts.file_format import dump
from scripts.forecasts.files import tidy
from scripts.forecasts.outcomes import outcomes
from scripts.forecasts.steo import next_month, one_per_edition, steo_workbooks
from scripts.ingestion.collectors import bea, bls
from scripts.sources.cpi import MONTHS, US_CPI_NEVER_PUBLISHED, monthly_metadata

FORMAT = "inflation/1"
FIRST_PERIOD = "2010-01"  # the Treasury's forecasts start here; the ONS series goes back to 1989
UK_CPI = "D7G7"
UK_FORECASTS = ("hmt_forecasts", "HMT_CPI_Q4")
US_CPI = "CUUR0000SA0"  # not seasonally adjusted, the index the official yearly rate is worked out from
US_CPI_PAGE = f"https://data.bls.gov/timeseries/{US_CPI}"
US_OUTLOOK = "CICPIUS"
US_PCE = "DPCERG"  # PCE, seasonally adjusted: the measure of the Federal Reserve's inflation projections
US_PCE_CORE = "DPCCRG"  # PCE excluding food and energy, from the same table
US_PCE_PAGE = "https://www.bea.gov/data/personal-consumption-expenditures-price-index"


def write_inflation(db, folder, served=None):
    """Write the file into a folder, or none when the archive has no inflation figures. Returns what went wrong."""
    return write_parts(db, folder / FILE, FORMAT, {"uk": uk_part, "us": us_part}, served)


def write_parts(db, path, form, builders, served):
    """Write an Economy page's file, one part per country, or none when no country has anything. A country whose part
    cannot be built keeps the one in `served`, the content of the file being shown, and never holds up the other.
    Returns what went wrong, one line per country."""
    before = {part["country"]: part for part in (served or {}).get("parts", ())}
    parts, problems = [], []
    for country, build in builders.items():
        try:
            part = build(db)
        except Exception as error:
            part = before.get(country)
            problems.append(f"{country.upper()} part: {type(error).__name__}: {error}")
        if part:
            parts.append(part)
    if parts:
        path.write_text(dump({"format": form, "parts": parts}), encoding="utf-8")
    return problems


def uk_part(db):
    figures, forecasts = uk_figures(db), newest_forecasts(db, *UK_FORECASTS)
    if forecasts:
        forecasts["accuracy"] = accuracy.treasury_cpi(db, uk_series(db))
    return figures and {"country": "uk", "figures": figures, "forecasts": forecasts}


def us_part(db):
    """The official CPI figures, EIA's forecast of them, BEA's PCE figures (all items and excluding food and energy) and
    the Fed's projections of PCE inflation. PCE is another measure than the consumer price index, so neither is ever
    drawn with the CPI figures."""
    figures, outlook, pce, pce_core = us_figures(db), us_outlook(db), us_pce(db), us_pce(db, US_PCE_CORE)
    projections = fed_projections.meetings(db, fed_projections.PCE)
    if outlook:
        outlook["accuracy"] = us_outlook_accuracy(db)
    if projections:
        projections["rule"] = RULES[fed_projections.PCE].shown()
        projections["accuracy"] = accuracy.fed_pce(db, pce)
    if not (figures or outlook or pce or pce_core or projections):
        return None
    return {"country": "us", "figures": figures, "outlook": outlook, "pce": pce, "pce_core": pce_core,
            "projections": projections}


def uk_series(db):
    """The newest saved copy of the ONS series, as the ONS gives it, or None."""
    saved = db.execute("SELECT raw_html FROM snapshots WHERE document_json ->> '$.source' = 'ons' "
                       "AND document_json ->> '$.title' = ? ORDER BY id DESC LIMIT 1", (UK_CPI,)).fetchone()
    return saved and json.loads(saved[0])


def uk_figures(db):
    """The newest saved copy of the ONS series: the yearly rate by month, with each month's bulletin."""
    if not (series := uk_series(db)):
        return None
    if series["description"]["cdid"] != UK_CPI or series["description"]["unit"] != "%":
        raise ValueError(f"The saved copy of {UK_CPI} is another series: {series['description']['title']}")
    releases = cpi_releases(db, "ons", "statistical_bulletin")
    values = []
    for month in series["months"]:
        period = f"{month['year']}-{MONTHS.index(month['month']) + 1:02d}"
        if period >= FIRST_PERIOD:
            released_on, url = releases.get(period, (None, None))
            values.append({"period": period, "value": float(month["value"]), "released_on": released_on, "url": url})
    if not values:
        raise ValueError(f"The saved copy of {UK_CPI} has no month from {FIRST_PERIOD} on.")
    return {"series_id": UK_CPI, "unit": "%", "url": "https://www.ons.gov.uk" + series["uri"], "values": values}


def cpi_releases(db, source, document_type):
    """Each reference month's release: its day and address. A corrected ONS bulletin keeps its release day."""
    releases = {}
    for raw, in db.execute("SELECT json_object('source', :source, 'title', document_json ->> '$.title', 'url', url, "
                           "'published_on', document_json ->> '$.published_on', "
                           "'metadata', document_json -> '$.metadata') FROM snapshots "
                           "WHERE document_json ->> '$.source' = :source "
                           "AND document_json ->> '$.metadata.document_type' = :type ORDER BY id",
                           {"source": source, "type": document_type}):
        release = json.loads(raw)
        if period := monthly_metadata(release).get("reference_period"):
            releases[period] = release["published_on"], release["url"]
    return releases


def us_figures(db):
    """The official US yearly rate by month, worked out from the saved copies of the BLS index, with each month's
    release. The copies cover different years, so they are joined, a newer one's figures replacing an older's."""
    index = {}
    for raw, in db.execute("SELECT raw_html FROM snapshots WHERE document_json ->> '$.source' = 'bls' "
                           "AND document_json ->> '$.title' = ? ORDER BY id", (US_CPI,)):
        index.update(bls.monthly_values(bls.parse(raw, US_CPI)))
    releases = cpi_releases(db, "bls", "cpi_release")
    values = []
    for period in months_with_a_base(index):
        rate, missing = yearly_rate(index, period)
        released_on, url = releases.get(period, (None, None))
        values.append({"period": period, "value": rate, "released_on": released_on, "url": url, "missing": missing})
    if all(month["value"] is None for month in values):
        return None
    return {"series_id": US_CPI, "unit": "%", "url": US_CPI_PAGE, "values": values}


def us_outlook(db):
    """EIA's newest edition holding the index: each month's yearly rate with the two cells it is worked out from.

    Only the workbooks the values were read from count: a re-issue collected since then has another release date and
    link, and perhaps other values, until the values are built again."""
    read = {snapshot for snapshot, in db.execute("SELECT DISTINCT snapshot_id FROM forecast_values WHERE series_id = ?",
                                                 (US_OUTLOOK,))}
    editions = one_per_edition(w for w in steo_workbooks(db) if w["snapshot_id"] in read)
    if not editions:
        return None
    newest = editions[-1]
    rows = db.execute("SELECT target_period, value, kind, cell, sheet FROM forecast_values "
                      "WHERE series_id = ? AND snapshot_id = ?", (US_OUTLOOK, newest["snapshot_id"])).fetchall()
    index = {period: value for period, value, *_ in rows}
    cells = {period: {"value": value, "cell": cell} for period, value, _, cell, _ in rows}
    # A forecast of a month already over when the outlook came out is EIA's estimate, in place of an official figure.
    kinds = {period: "estimate" if kind == "forecast" and period < newest["edition"] else kind
             for period, _, kind, *_ in rows}
    values = []
    for period in months_with_a_base(index):
        rate, missing = yearly_rate(index, period)
        values.append({"period": period, "value": rate, "kind": kinds.get(period), "index": cells.get(period),
                       "year_before": cells.get(year_before(period)), "missing": missing})
    return {"series_id": US_OUTLOOK, "unit": "%", **{k: newest[k] for k in ("edition", "released_on", "file_name", "url")},
            "sheet": rows[0][4], "values": values}


def us_outlook_accuracy(db):
    """How EIA's monthly forecasts of the yearly rate did, by months ahead. Each forecast's rate and each outcome's rate
    is worked out within one edition: the outcome's in the newest outlook that records the month as history (the latest)
    and in the first that did. A month whose rate needs October 2025, which BLS never published, is left out of both
    and counted as missing."""
    index, forecasts, missing = {}, [], {}
    for edition, period, value, kind in db.execute("SELECT edition, target_period, value, kind FROM forecast_values "
                                                   "WHERE series_id = ?", (US_OUTLOOK,)):
        index.setdefault(edition, {})[period] = value
        if kind == "forecast":
            forecasts.append({"edition": edition, "period": period})
    for f in forecasts:
        f["value"], why = yearly_rate(index[f["edition"]], f["period"])
        if any(month in US_CPI_NEVER_PUBLISHED for month in (f["period"], year_before(f["period"]))):
            missing[f["period"]] = why
    held = {}
    for outcome in outcomes(db):
        if outcome["series_id"] != US_OUTLOOK or outcome["target_period"] in missing:
            continue
        rates = {name: yearly_rate(index[outcome[key]["edition"]], outcome["target_period"])[0]
                 for name, key in (("latest", "latest"), ("first", "first_reported"))}
        if None not in rates.values():
            held[outcome["target_period"]] = rates
    return accuracy.block(US_OUTLOOK, US_OUTLOOK, {"latest": "the newest outlook to record the month",
                                                   "first": "the first outlook to record the month"},
                          [f for f in forecasts if f["value"] is not None or f["period"] in missing], held, yearly=False,
                          missing=missing)


def us_pce(db, series=US_PCE):
    """PCE inflation (or, with US_PCE_CORE, PCE excluding food and energy) from the saved copies of BEA's table, each
    month's and each year's fourth quarter on the fourth quarter before. A copy is saved only when a figure changed, on
    the day it was first seen, so a month's first and latest index come from reading the copies in order. Rates use the latest index; a year's first rate is the one the
    earliest copy able to work it out gave. Nothing here says what was known before the first copy."""
    copies = [(retrieved_at[:10], bea.parse(raw)[series]) for raw, retrieved_at in db.execute(
        "SELECT raw_html, retrieved_at FROM snapshots WHERE document_json ->> '$.source' = 'bea' "
        "AND document_json ->> '$.title' = ? ORDER BY id", (bea.TABLE,))]
    if not copies:
        return None
    held = first_and_latest(copies)
    index = {period: latest["value"] for period, (_, latest) in held.items()}
    rates = first_and_latest([(day, fourth_quarter_rates(values)) for day, values in copies])
    values = []
    for period in months_with_a_base(index):
        rate, missing = yearly_rate(index, period, never_published={})
        first, latest = held.get(period, (None, None))
        values.append({"period": period, "value": rate, "missing": missing, "index": latest,
                       "first": first if first != latest else None})
    if not values:
        return None  # no month has a base a year earlier
    years = []
    for year in range(int(min(index)[:4]) + 1, int(max(index)[:4]) + 1):
        first, latest = rates.get(year, (None, None))
        lacking = next((m for m in quarter_months(year - 1) + quarter_months(year) if m not in index), None)
        years.append({"year": str(year), "value": latest and latest["value"], "seen_on": latest and latest["seen_on"],
                      "first": first if first != latest else None,
                      "missing": lacking and f"the site holds no figure for {month_name(lacking)}"})
    return {"series_id": series, "unit": "%", "url": US_PCE_PAGE, "values": values, "years": years}


def first_and_latest(copies):
    """{key: (first, latest)} from (day, {key: value}) in the order they were saved, each {value, seen_on}: the latest
    with the day it first appeared, which a later copy holding the same value does not move."""
    held = {}
    for day, values in copies:
        for key, value in values.items():
            first, latest = held.get(key, (None, None))
            if latest is None or latest["value"] != value:
                latest = {"value": value, "seen_on": day}
            held[key] = (first or latest, latest)
    return held


def quarter_months(year):
    return [f"{year}-{month}" for month in ("10", "11", "12")]


def fourth_quarter_rates(index):
    """{year: per cent} for each year whose October to December and the year before's are all in the index: the
    average of the three months against the same average a year earlier, the Fed's fourth quarter on fourth quarter."""
    def average(year):
        months = quarter_months(year)
        return sum(index[m] for m in months) / 3 if all(m in index for m in months) else None

    years = sorted({int(period[:4]) for period in index})
    return {year: tidy(100 * (average(year) / average(year - 1) - 1)) for year in years
            if average(year) is not None and average(year - 1) is not None}


def month_name(period):
    return f"{MONTHS[int(period[5:]) - 1]} {period[:4]}"


def year_before(period):
    return f"{int(period[:4]) - 1}{period[4:]}"


def months_with_a_base(index):
    """Every month from a year after the index starts to its end, whether or not it has a figure."""
    if not index:
        return []
    period, last = max(FIRST_PERIOD, f"{int(min(index)[:4]) + 1}{min(index)[4:]}"), max(index)
    months = []
    while period <= last:
        months.append(period)
        period = next_month(period)
    return months


def yearly_rate(index, period, never_published=US_CPI_NEVER_PUBLISHED):
    """A month's index against the same index twelve months earlier, in per cent, and None; or None and the reason. A
    month the statistics office never published gives no rate, even where the index holds an estimate for it. BLS's
    missing October 2025 is the default; BEA published that month, so the PCE rates pass none."""
    before = year_before(period)
    lacking = next((m for m in (period, before) if m in never_published or index.get(m) is None), None)
    if lacking is None:
        return tidy(100 * (index[period] / index[before] - 1)), None
    name = month_name(lacking)
    if lacking not in never_published:
        return None, f"the site holds no figure for {name}"
    why = never_published[lacking]
    return None, why if lacking == period else f"it compares prices with {name}, and {why}"


def newest_forecasts(db, source, series_id):
    """The newest edition's forecasts, one per target period, or None before any was collected."""
    rows = db.execute("""SELECT edition, url, target_period, statistic, value, locator FROM yearly_forecasts
                         WHERE source_id = :source AND series_id = :series AND edition = (
                             SELECT max(edition) FROM yearly_forecasts WHERE source_id = :source AND series_id = :series)
                         ORDER BY target_period""", {"source": source, "series": series_id}).fetchall()
    if not rows:
        return None
    targets = {}
    for _, _, period, statistic, value, locator in rows:
        target = targets.setdefault(period, {"period": period, "average": None, "lowest": None, "highest": None})
        target[statistic] = {"value": value, "read_from": locator}
    return {"series_id": series_id, "unit": "%", "edition": rows[0][0], "url": rows[0][1],
            "targets": list(targets.values())}
