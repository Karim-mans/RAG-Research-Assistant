"""Latest observations from EIA's open data API: daily Henry Hub, Brent and WTI spot prices, weekly working gas in
storage. WTI is not requested yet (`on_hold`).

The values go to the archive's latest_observations table, not to snapshots, so they are neither indexed nor searched.
The series files show only those for months no Short-Term Energy Outlook edition has recorded yet
(scripts/forecasts/files.py), as provisional values and never as outcomes (scripts/forecasts/outcomes.py).

Each series is read from LOOKBACK before the last day saved, so that a revision to a recent value is seen, through the
end of the window. The first run starts at the registry's coverage start, and an explicit --since reads again from
that day. A saved value that EIA revised is replaced there, and the observation_versions table keeps both with the
time each was first seen.

The API needs a free key (https://www.eia.gov/opendata/register.php) in EIA_API_KEY. The key travels in the request's
address, the only place the API documents for it, so it is kept out of what is saved and out of every error.

EIA's weekly storage covers the Lower 48 states. The outlook's end-of-month figure is the US total, which adds
Alaska's working gas (27 billion cubic feet in January 2025, about 1%).
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import json
import math
import os
from urllib.error import HTTPError
from urllib.parse import urlencode

from ..common import LeftAlone, endpoints
from ..refusals import without_key

KEY_SETTING = "EIA_API_KEY"
MAX_ROWS = 5000  # the most the API returns for one request: about twenty years of daily prices
# The days without a newer value after which a series has stopped, by its frequency: EIA posts a week's daily prices together.
STOPPED_AFTER = {"daily": 14, "weekly": 21}
LOOKBACK = timedelta(days=30)  # an older value that EIA revises is seen only by a run with an explicit --since


@dataclass(frozen=True)
class Feed:
    series_id: str  # the outlook series the values are shown beside (scripts/forecasts/series.py)
    route: str
    api_series: str
    frequency: str
    units: str  # as the API writes them: the outlook series' own unit
    # True while collecting the series is not approved: it is never requested. Deleting it from the feed's line starts it.
    on_hold: bool = False


FEEDS = (
    Feed("NGHHUUS", "natural-gas/pri/fut", "RNGWHHD", "daily", "$/MMBTU"),
    Feed("BREPUUS", "petroleum/pri/spt", "RBRTE", "daily", "$/BBL"),
    # The API's name and unit for WTI are not confirmed by a request: check its first reply before taking it off hold.
    Feed("WTIPUUS", "petroleum/pri/spt", "RWTC", "daily", "$/BBL", on_hold=True),
    Feed("NGWGPUS", "natural-gas/stor/wkly", "NW2_EPG0_SWO_R48_BCF", "weekly", "BCF"),
)


def api_request(feed, start, end):
    """The route and query for one series and an inclusive date range, without the key: what is saved and shown."""
    query = [("frequency", feed.frequency), ("data[0]", "value"), ("facets[series][]", feed.api_series),
             ("start", start.isoformat()), ("end", end.isoformat()), ("length", MAX_ROWS)]
    return f"{feed.route}/data/?{urlencode(query, safe='[]')}"


def download(read, request, key):
    url = f"{endpoints('eia_api')['API']}{request}&{urlencode({'api_key': key})}"
    try:
        return read(url)
    except Exception as error:
        # Raised afresh, without the original, so that no message or traceback can carry the key.
        # fetch leaves the key out of what it says of a refusal.
        said = str(error) if isinstance(error, (HTTPError, LeftAlone)) else without_key(str(error), url)
        reason = f"{type(error).__name__}: {said}".replace(key, "[key]")
    raise RuntimeError(f"EIA's data API did not answer {request} ({reason})")


def parse(raw, feed):
    """The (date, value) pairs in a reply, refusing one that is cut short or about another series or unit."""
    response = json.loads(raw).get("response") or {}
    rows = response.get("data")
    if not rows:
        raise ValueError(f"EIA's data API returned no values for {feed.api_series}.")
    if int(response["total"]) > len(rows):
        raise ValueError(f"EIA's data API returned {len(rows)} of {response['total']} values for {feed.api_series}.")
    observations = []
    for row in rows:
        if (row["series"], row["units"].upper()) != (feed.api_series, feed.units):
            raise ValueError(f"EIA's data API returned {row['series']} in {row['units']}, "
                             f"not {feed.api_series} in {feed.units}.")
        if row["value"] is None:
            continue  # a day without a price
        value = float(row["value"])
        if not math.isfinite(value):
            raise ValueError(f"EIA's data API returned {row['value']} for {feed.api_series} on {row['period']}.")
        observations.append((date.fromisoformat(row["period"]), value))
    return observations


def start_day(run, feed):
    """LOOKBACK before the last day saved, or the coverage start; the window's own start if one was asked for."""
    if run.reconcile_since is None:
        return run.since
    last, = run.db.execute("SELECT max(observed_on) FROM latest_observations WHERE series_id = ?",
                           (feed.series_id,)).fetchone()
    return max(date.fromisoformat(last) - LOOKBACK, run.reconcile_since) if last else run.reconcile_since


def save(db, feed, observations, request):
    """Save the values and return how many are new or revised. An unchanged one keeps the request that first read it;
    a new or revised one is also added to the versions."""
    changed = 0
    now = datetime.now(timezone.utc).isoformat()
    with db:
        for day, value in observations:
            if db.execute(
                    """INSERT INTO latest_observations VALUES (?, ?, ?, ?, ?)
                       ON CONFLICT(series_id, frequency, observed_on)
                       DO UPDATE SET value = excluded.value, request = excluded.request WHERE value != excluded.value""",
                    (feed.series_id, day.isoformat(), feed.frequency, value, request)).rowcount:
                db.execute("INSERT INTO observation_versions VALUES (?, ?, ?, ?, ?, ?)",
                           (feed.series_id, day.isoformat(), feed.frequency, value, request, now))
                changed += 1
    return changed


def collect(run):
    key = os.getenv(KEY_SETTING, "").strip()
    if not key:
        raise ValueError(f"{KEY_SETTING} is not set: EIA's data API needs a free key "
                         "(https://www.eia.gov/opendata/register.php).")
    failed = []
    for feed in FEEDS:  # one that fails does not keep the others back, and is read from its own last day next time
        if feed.on_hold:
            continue
        try:
            request = api_request(feed, start_day(run, feed), run.until)
            observations = parse(download(run.read, request, key), feed)
            run.observations += save(run.db, feed, observations, request)
            run.processed += len(observations)
            newest, = run.db.execute("SELECT max(observed_on) FROM latest_observations WHERE series_id = ?",
                                     (feed.series_id,)).fetchone()
            if newest and (run.until - date.fromisoformat(newest)).days > STOPPED_AFTER[feed.frequency]:
                run.note(f"EIA's data API has given no {feed.frequency} value of {feed.api_series} after {newest}.")
        except Exception as error:
            failed.append(f"{feed.series_id}: {error}")
    if failed:
        raise RuntimeError("; ".join(failed))
