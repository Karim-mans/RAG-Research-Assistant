"""The sample forecasters.json the Compare forecasters page is built and tested against. Every figure in it is invented.

It stands as if read in April 2027: 2025 and 2026 are over, 2027 is under way, 2028 and 2029 are ahead. It holds a corrected
World Bank figure, a re-issued EIA edition, a survey that never covers the current year and an IMF that is not counted.

python -m tests.forecaster_sample writes it to web/src/forecasters/fixtures/forecasters.json."""

from itertools import pairwise
from pathlib import Path

from scripts.forecasters.file_format import FILE, FORMAT
from scripts.forecasters.registry import FORECASTERS, PRICES
from scripts.forecasts.file_format import dump

PATH = Path(__file__).resolve().parents[1] / "web/src/forecasters/fixtures" / FILE
READ_ON = "2027-04-30"
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
          "December")
LINK = "https://example.org/"
REAL = {"brent": {"2025": 69.04, "2026": 94.37}, "us_gas": {"2025": 3.52, "2026": 3.41}}

# What the invented EIA expected of each year in some editions; the ones between lie on a straight line.
EIA = {
    "BREPUUS": {"2025": {"2025-01": 74.31, "2025-06": 65.97, "2025-12": 68.91},
                "2026": {"2025-01": 66.46, "2025-12": 55.08, "2026-02": 57.69, "2026-05": 89.12, "2026-12": 95.8},
                "2027": {"2026-01": 54.02, "2026-05": 74.6, "2026-12": 85.0, "2027-04": 81.24},
                "2028": {"2027-01": 76.5, "2027-04": 73.15}},
    "NGHHUUS": {"2025": {"2025-01": 3.14, "2025-06": 4.02, "2025-12": 3.56},
                "2026": {"2025-01": 3.97, "2025-12": 4.01, "2026-05": 3.62, "2026-12": 3.42},
                "2027": {"2026-01": 4.59, "2026-12": 2.91, "2027-04": 3.18},
                "2028": {"2027-01": 3.4, "2027-04": 3.55}},
}
# Everyone else's: edition, its name, its publication and the years it gives.
OTHERS = {
    "WB_BRENT": [("2025-04", "April 2025", "2025-04-29", {"2025": 64.0, "2026": 60.0}),
                 ("2025-10", "October 2025", "2025-10-29", {"2025": 68.0, "2026": 60.0, "2027": 65.0}),
                 ("2026-04", "April 2026", "2026-04-28", {"2026": 86.0, "2027": 70.0}),
                 ("2026-10", "October 2026", "2026-10-28", {"2026": 91.0, "2027": 79.0, "2028": 70.0}),
                 ("2027-04", "April 2027", "2027-04-27", {"2027": 80.0, "2028": 72.0})],
    "ECB_SPF_BRENT": [("2025-01", "First quarter of 2025", "2025-01-31", {"2026": 72.5, "2027": 72.8}),
                      ("2025-04", "Second quarter of 2025", "2025-04-22", {"2026": 70.2, "2027": 70.3}),
                      ("2025-07", "Third quarter of 2025", "2025-07-25", {"2026": 65.1, "2027": 66.7}),
                      ("2025-10", "Fourth quarter of 2025", "2025-10-31", {"2026": 64.4, "2027": 66.4}),
                      ("2026-01", "First quarter of 2026", "2026-02-06", {"2027": 62.0, "2028": 63.9}),
                      ("2026-04", "Second quarter of 2026", "2026-05-04", {"2027": 74.1, "2028": 72.0}),
                      ("2026-07", "Third quarter of 2026", "2026-07-24", {"2027": 73.2, "2028": 70.3}),
                      ("2026-10", "Fourth quarter of 2026", "2026-10-30", {"2027": 79.7, "2028": 74.1}),
                      ("2027-01", "First quarter of 2027", "2027-02-05", {"2028": 73.4, "2029": 71.8}),
                      ("2027-04", "Second quarter of 2027", "2027-04-23", {"2028": 72.6, "2029": 71.1})],
    "AU_REQ_BRENT": [("2025-03", "March 2025", "2025-03-31", {"2025": 71.0, "2026": 68.0}),
                     ("2025-06", "June 2025", "2025-06-30", {"2025": 67.0, "2026": 62.0}),
                     ("2025-09", "September 2025", "2025-09-29", {"2025": 68.0, "2026": 60.0}),
                     ("2025-12", "December 2025", "2025-12-18", {"2025": 69.0, "2026": 58.0, "2027": 52.0}),
                     ("2026-06", "June 2026", "2026-06-29", {"2026": 93.0, "2027": 78.0}),
                     ("2026-12", "December 2026", "2026-12-21", {"2026": 96.0, "2027": 92.0, "2028": 71.0}),
                     ("2027-03", "March 2027", "2027-03-30", {"2027": 84.0, "2028": 72.0, "2029": 70.0})],
    "IMF_WEO_OIL": [("2025-04", "April 2025", "2025-04-22", {"2025": 66.9, "2026": 62.4}),
                    ("2025-10", "October 2025", "2025-10-14", {"2025": 68.9, "2026": 65.8}),
                    ("2026-04", "April 2026", "2026-04-14", {"2026": 82.2, "2027": 76.0}),
                    ("2026-10", "October 2026", "2026-10-13", {"2026": 95.7, "2027": 83.1}),
                    ("2027-04", "April 2027", "2027-04-13", {"2027": 80.4, "2028": 74.9})],
    "WB_US_GAS": [("2025-04", "April 2025", "2025-04-29", {"2025": 3.3, "2026": 3.4}),
                  ("2025-10", "October 2025", "2025-10-29", {"2025": 3.5, "2026": 3.9, "2027": 3.9}),
                  ("2026-04", "April 2026", "2026-04-28", {"2026": 3.8, "2027": 4.0}),
                  ("2026-10", "October 2026", "2026-10-28", {"2026": 3.5, "2027": 3.7, "2028": 3.9}),
                  ("2027-04", "April 2027", "2027-04-27", {"2027": 3.3, "2028": 3.6})],
}
CORRECTED = ("WB_BRENT", "2026-04", "2027", 71.0, "2026-05-06")
REISSUED = "2026-06"


def months(first, last):
    n, end = (int(m[:4]) * 12 + int(m[5:]) - 1 for m in (first, last))
    return [f"{i // 12}-{i % 12 + 1:02d}" for i in range(n, end + 1)]


def between(known):
    """Every edition's figure from the few written down."""
    named = sorted(known)
    for start, end in pairwise(named):
        span = months(start, end)
        for n, month in enumerate(span[:-1]):
            yield month, round(known[start] + (known[end] - known[start]) * n / (len(span) - 1), 2)
    yield named[-1], known[named[-1]]


def eia(series):
    figures = {year: dict(between(known)) for year, known in EIA[series].items()}
    editions = []
    for edition in months("2025-01", "2027-04"):
        day = f"{edition}-{'16' if edition == REISSUED else '09'}"
        # Each edition knows the months before its own.
        given = [{"year": year, "value": held[edition], "locator": "2tab, the mean of the twelve months", "available_from": day,
                  "recorded_months": max(0, int(edition[5:]) - 1) if edition[:4] == year else 0}
                 for year, held in sorted(figures.items()) if edition in held]
        editions.append({"edition": edition, "name": f"{MONTHS[int(edition[5:]) - 1]} {edition[:4]}", "published_on": day,
                         "url": f"{LINK}outlook-{edition}.xlsx", **({"reissued": True} if edition == REISSUED else {}),
                         "figures": given})
    return editions


def other(series):
    editions = []
    for edition, name, day, years in OTHERS[series]:
        figures = []
        for n, (year, value) in enumerate(years.items()):
            figures.append({"year": year, "value": value, "locator": f"Table 1, column {n + 1}", "available_from": day,
                            **({"contributors": 36 + n} if series == "ECB_SPF_BRENT" else {})})
            if (series, edition, year) == CORRECTED[:3]:
                figures.append({"year": year, "value": CORRECTED[3], "locator": f"Table 1, column {n + 1}",
                                "available_from": CORRECTED[4], "corrected": True})
        editions.append({"edition": edition, "name": name, "published_on": day, "url": f"{LINK}{series.lower()}-{edition}",
                         "figures": figures})
    return editions


def sample():
    def forecaster(f):
        return {"series_id": f.series, "name": f.name, "publication": f.publication, "counted": f.counted, "note": f.note,
                "read_on": READ_ON, "editions": eia(f.series) if f.series in EIA else other(f.series)}

    return {"format": FORMAT, "prices": [
        {"id": price.id, "label": price.label, "unit": price.unit,
         "real": {"series_id": price.outcome, "years": [
             {"year": year, "value": value, "edition": "2027-04", "published_on": "2027-04-09",
              "url": f"{LINK}outlook-2027-04.xlsx"} for year, value in REAL[price.id].items()]},
         "forecasters": [forecaster(f) for f in FORECASTERS if f.price == price.id]} for price in PRICES]}


if __name__ == "__main__":
    PATH.write_text(dump(sample()), encoding="utf-8")
