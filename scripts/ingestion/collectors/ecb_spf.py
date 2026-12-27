"""The ECB Survey of Professional Forecasters' expected oil price, from the ECB's data service.

Each quarterly round asks the forecasters what they expect the oil price to average in coming calendar years. The data
service gives, for each year and round, the average (AVG) and how many forecasters gave a figure (NUM); only those two
are asked for, never one forecaster's answer. The figures go to the archive's forecaster_figures table, not to
snapshots, so they are neither indexed nor searched, and the reply is not saved: each figure records its series key,
round and the reply's digest.

The data service gives no publication day, so each round's is the one on the ECB's list of survey releases.

python -m scripts.ingestion.collectors.ecb_spf is a free dry run: it lists the replies, sizes and figures and saves
nothing.
"""

import csv
from datetime import date
from hashlib import sha256
import io
from itertools import groupby
import re
from urllib.parse import urljoin

from scripts.forecasters import store
from scripts.forecasters.registry import FORECASTERS

from ..common import endpoints, fetch, paced, parse_html

SOURCE = "ecb_spf"
SERIES = "ECB_SPF_BRENT"
REQUEST_INTERVAL = 2  # seconds between requests
MAX_BYTES = 1_000_000  # the data service's reply had 43,253 and the list of releases 175,922 (2026-12-27)
FIRST_ROUND = "2025-Q1"  # where the EIA's archive on the site begins
KINDS = {"AVG": "average", "NUM": "number of forecasters"}
COLUMNS = {"KEY", "FCT_HORIZON", "FCT_SOURCE", "TIME_PERIOD", "OBS_VALUE", "UNIT", "UNIT_MULT"}
AVERAGE = re.compile(r"[0-9]+(\.[0-9]+)?")  # as every average so far; float() would also read 1_00, 1e2 or " 100"
QUARTERS = ("First", "Second", "Third", "Fourth")
PAGE = re.compile(r"https://www\.ecb\.europa\.eu/stats/ecb_surveys/survey_of_professional_forecasters/html/"
                  r"ecb\.spf(20[0-9]{2})q([1-4])(?:~[0-9a-f]+)?\.en\.html")
if {SERIES} != {f.series for f in FORECASTERS if f.source == SOURCE}:
    raise ValueError("The ECB survey's series is not the registry's.")


def edition_of(survey_round):
    """(edition, its name) of a round such as 2025-Q3: the month the round's quarter begins."""
    year, quarter = survey_round[:4], int(survey_round[-1])
    return f"{year}-{3 * quarter - 2:02d}", f"{QUARTERS[quarter - 1]} quarter of {year}"


def round_of(edition):
    return f"{edition[:4]}-Q{(int(edition[5:]) + 2) // 3}"


def parse(raw):
    """{round: {year: (average, forecasters, series key)}} of the rows for calendar years, from FIRST_ROUND on."""
    found = {}
    for row in _rows(raw):
        year, survey_round, kind = row["FCT_HORIZON"], row["TIME_PERIOD"], row["FCT_SOURCE"]
        # Only averages and counts are asked for. Anything else could be one forecaster's answer.
        if kind not in KINDS or row["KEY"] != f"SPF.Q.U2.ASSU.OIL.{year}.Q.{kind}":
            raise _refused(f"it holds a row other than an average or a count: {row['KEY']}")
        # A rolling horizon's period is the quarter it ends in, not the round.
        if not re.fullmatch(r"20[0-9]{2}", year):
            continue
        if not re.fullmatch(r"20[0-9]{2}-Q[1-4]", survey_round):
            raise _refused(f"its {KINDS[kind]} for {year} is of a round named {survey_round!r}")
        # A figure for the round's own year or an earlier one would be partly known: the survey covers next year on.
        if survey_round < FIRST_ROUND or year <= survey_round[:4]:
            continue
        if row["UNIT"] != "USD":
            raise _refused(f"the {KINDS[kind]} for {year} in the round {survey_round} is in {row['UNIT']}, not USD")
        if row["UNIT_MULT"] != "0":  # the power of ten the figure is in: 0 in every row so far
            raise _refused(f"the {KINDS[kind]} for {year} in the round {survey_round} has a unit multiplier of "
                           f"{row['UNIT_MULT']!r}, not 0")
        figure = found.setdefault(survey_round, {}).setdefault(year, {})
        if kind in figure:
            raise _refused(f"the {KINDS[kind]} for {year} in the round {survey_round} is given twice")
        figure[kind] = row
    if not found:
        raise _refused(f"it holds no oil price for a calendar year from the round {FIRST_ROUND} on")
    return {survey_round: _round(survey_round, years) for survey_round, years in found.items()}


def _rows(raw):
    try:
        rows = csv.DictReader(io.StringIO(raw.decode("utf-8")))
        return rows if COLUMNS <= set(rows.fieldnames or ()) else []
    except UnicodeDecodeError:
        return []


def _round(survey_round, years):
    """Each year the round gives must be one of the five after its own, and the next two are always there."""
    own = int(survey_round[:4])
    if outside := [year for year in sorted(years) if int(year) > own + 5]:
        raise _refused(f"the round {survey_round} gives {outside[0]}, outside {own + 1} to {own + 5}")
    if missing := [str(year) for year in (own + 1, own + 2) if str(year) not in years]:
        raise _refused(f"the round {survey_round} gives no figure for {missing[0]}")
    found = {}
    for year, rows in sorted(years.items()):
        if "NUM" not in rows:
            raise _refused(f"the round {survey_round} gives an average for {year} without the number of forecasters")
        if "AVG" not in rows:
            raise _refused(f"the round {survey_round} gives the number of forecasters for {year} without an average")
        average, count = rows["AVG"]["OBS_VALUE"], rows["NUM"]["OBS_VALUE"]
        if not AVERAGE.fullmatch(average):
            raise _refused(f"the average for {year} in the round {survey_round} is {average!r}")
        if not re.fullmatch(r"[1-9][0-9]*", count):
            raise _refused(f"the number of forecasters for {year} in the round {survey_round} is {count!r}")
        found[year] = (float(average), int(count), rows["AVG"]["KEY"])
    return found


def _refused(why):
    return ValueError(f"The ECB survey's data service's reply is refused: {why}.")


def releases(raw, url):
    """{round: (publication day, the round's page)} from the list of survey releases. Each entry is a day and the
    links of that day's release; a press release and annexes may share the day, so the round is read from the link to
    its own page, whose title does not always name it."""
    found = {}
    for term in parse_html(raw).xpath("//dt[@isodate]"):
        for href in term.xpath("following-sibling::dd[1]/div[@class='title']/a/@href"):
            if not (page := PAGE.fullmatch(urljoin(url, href))):
                continue
            year, quarter = page.groups()
            survey_round, said = f"{year}-Q{quarter}", term.get("isodate")
            if survey_round < FIRST_ROUND:  # never read, so an odd old entry stops nothing
                continue
            try:
                day = date.fromisoformat(said)
            except ValueError:
                raise _unlisted(f"dates the round {survey_round} {said!r}") from None
            if (day.year, (day.month + 2) // 3) != (int(year), int(quarter)):
                raise _unlisted(f"dates the round {survey_round} {day}, outside its quarter")
            if survey_round in found and found[survey_round][0] != day:
                raise _unlisted(f"lists the round {survey_round} on {min(day, found[survey_round][0])} and on "
                                f"{max(day, found[survey_round][0])}")
            found[survey_round] = (day, page.group())
    if not found:
        raise _unlisted(f"lists no round of the survey from {FIRST_ROUND} on")
    return found


def _unlisted(why):
    return ValueError(f"The ECB survey's list of survey releases is refused: it {why}.")


def due(day):
    """The rounds that should be out by a day: each once its quarter's second month is over. Since 2018 each round has
    been released in its quarter's first two months, the latest on 6 February and 5 May."""
    return [f"{year}-Q{quarter}" for year in range(int(FIRST_ROUND[:4]), day.year + 1) for quarter in range(1, 5)
            if f"{year}-Q{quarter}" >= FIRST_ROUND and day >= _month_after(year, 3 * quarter - 1)]


def _month_after(year, month):
    return date(year + month // 12, month % 12 + 1, 1)


def figures(raw, listing, listing_url):
    """The figures to save, as dicts of the table's columns, and the rounds that wait for a publication day."""
    return _figures(raw, releases(listing, listing_url))


def _figures(raw, published):
    digest = sha256(raw).hexdigest()
    found, waiting = [], []
    for survey_round, years in sorted(parse(raw).items()):
        if survey_round not in published:
            waiting.append(survey_round)
            continue
        day, url = published[survey_round]
        edition, name = edition_of(survey_round)
        for year, (value, forecasters, key) in sorted(years.items()):
            found.append({"source_id": SOURCE, "series_id": SERIES, "edition": edition, "edition_name": name,
                          "target_year": year, "value": value, "contributors": forecasters,
                          "published_on": day.isoformat(), "url": url, "locator": f"{key}, {survey_round}",
                          "sha256": digest})
    return found, waiting


def replies(read):
    """The data service's reply, the list of releases and its address."""
    access = endpoints(SOURCE)
    found = []
    for role, what in (("API", "data service's reply"), ("Listing", "list of survey releases")):
        raw = read(access[role])
        if len(raw) > MAX_BYTES:
            raise ValueError(f"The ECB survey's {what} is {len(raw):,} bytes, over {MAX_BYTES:,}.")
        found.append(raw)
    return *found, access["Listing"]


def collect(run):
    raw, listing, listing_url = replies(run.read)
    published = releases(listing, listing_url)
    found, waiting = _figures(raw, published)
    held = {round_of(edition) for edition, in run.db.execute(
        "SELECT DISTINCT edition FROM forecaster_figures WHERE source_id = ?", (SOURCE,))}
    if lost := sorted(held - {round_of(figure["edition"]) for figure in found}):
        where = "list of survey releases" if lost[0] in waiting else "data service's reply"
        raise ValueError(f"The ECB survey's {_names(lost[:1])} was saved before and is no longer in its {where}. "
                         "The saved figures stay.")
    # The page shows a price to the nearest cent, so a change it would not show keeps the value saved before.
    newest = {(edition, year): value for edition, year, value in run.db.execute(
        "SELECT edition, target_year, value FROM forecaster_figures WHERE source_id = ? AND series_id = ? ORDER BY copy",
        (SOURCE, SERIES))}
    for figure in found:
        before = newest.get((figure["edition"], figure["target_year"]))
        if before is not None and round(before, 2) == round(figure["value"], 2):
            figure["value"] = before
    run.observations += store.save(run.db, found)
    run.files += 1
    run.processed += len({figure["edition"] for figure in found})
    if waiting:
        run.note(f"The ECB survey's {_names(waiting)} {'is' if len(waiting) == 1 else 'are'} in its data service but "
                 "not in its list of survey releases, so it has no publication day yet and is not saved.")
    late = [each for each in due(run.until) if each not in {round_of(figure["edition"]) for figure in found} | {*waiting}]
    if absent := [each for each in late if each not in published]:
        run.note(f"The ECB survey's {_names(absent)} should be out and {'is' if len(absent) == 1 else 'are'} in neither "
                 "its data service nor its list of survey releases.")
    if unserved := [each for each in late if each in published]:
        run.note(f"The ECB survey's {_names(unserved)} should be out and {'is' if len(unserved) == 1 else 'are'} in "
                 "its list of survey releases but not in its data service, so it is not saved.")


def _names(rounds):
    return ", ".join("round of the " + edition_of(survey_round)[1].lower() for survey_round in rounds)


def dry_run(read):
    """Print what would be fetched and kept. Nothing is saved."""
    raw, listing, listing_url = replies(read)
    found, waiting = figures(raw, listing, listing_url)
    store.check(found)
    print(f"{len(raw):>9,} bytes  {endpoints(SOURCE)['API']}\n{len(listing):>9,} bytes  {listing_url}")
    for _, each in groupby(found, key=lambda figure: figure["edition"]):
        each = list(each)
        print(f"  {each[0]['edition_name']}, published {each[0]['published_on']}, {each[0]['url']}: " + ", ".join(
            f"{f['target_year']} = {f['value']:g} from {f['contributors']} ({f['locator']})" for f in each))
    if waiting:
        print(f"  Waiting for a publication day: {_names(waiting)}")


if __name__ == "__main__":
    dry_run(paced(fetch, REQUEST_INTERVAL))
