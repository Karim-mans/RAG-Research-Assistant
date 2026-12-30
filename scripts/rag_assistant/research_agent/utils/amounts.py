"""The amounts and dates written in a text, for the check of a statement's own words (wording.py).

The daily briefing reads its sentences with helpers much like these (scripts/briefing). They are kept apart on purpose:
its check asks that a sentence say what its claims say, while this one looks for a figure anywhere in a long passage, so a
change that suits one could let errors through the other. The briefing also runs the Research Assistant, so this side
must not import that one.
"""

from itertools import pairwise
import re

from scripts.sources.cpi import MONTHS

from .citations import comparable

# A month as its whole name or its abbreviation, in capitals, so "market", "declined" and the verb "may" are no month.
_MONTH_WORD = rf"(?:{'|'.join(MONTHS)}|Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sept?|Oct|Nov|Dec)\.?"
_DAY_DATES = (re.compile(rf"\b(?P<month>{_MONTH_WORD}) (?P<day>\d{{1,2}})(?:st|nd|rd|th)?\b(?:,? (?P<year>\d{{4}})\b)?"),
              re.compile(rf"\b(?P<day>\d{{1,2}})(?:st|nd|rd|th)? (?P<month>{_MONTH_WORD})(?: (?P<year>\d{{4}})\b)?"))
# Only 01 to 12 are months: "2025-26" is two years.
_MONTH_NUMBER = r"(?P<month>0[1-9]|1[0-2])"
_ISO_DATE = re.compile(rf"\b(?P<year>\d{{4}})-{_MONTH_NUMBER}-(?P<day>\d{{2}})\b")
_MONTH_YEAR = re.compile(rf"\b(?P<month>{_MONTH_WORD}) (?P<year>\d{{4}})\b")
_ISO_MONTH = re.compile(rf"\b(?P<year>\d{{4}})-{_MONTH_NUMBER}\b")
# A season of two years in a row: "2025-26", "2025/26", "2025 to 2026".
_SEASON = re.compile(r"\b(?P<first>\d{4}) ?(?:-|/| to ) ?(?P<second>\d{4}|\d{2})\b(?!-\d)")

_WATT_HOURS = {"kilo": "kWh", "mega": "MWh", "giga": "GWh", "tera": "TWh"}
# The units read after a number, as they may be written once units_one_way() has read the text.
_AFTER = [(r"percentage points?\b|pp\b", "percentage points"), (r"%|per ?cent\b", "%"),
          (r"euro[- ]?cents?\b", "euro cents"), (r"cents?\b|ct\b", "cents"),
          (r"pence\b|p\b", "pence"), (r"cubic f(?:ee|oo)t\b", "cubic feet"), (r"cubic met(?:re|er)s?\b", "cubic metres"),
          (r"kwh\b", "kWh"), (r"mwh\b", "MWh"), (r"gwh\b", "GWh"), (r"twh\b", "TWh"),
          (r"kw\b", "kW"), (r"mw\b", "MW"), (r"gw\b", "GW"),
          (r"b/d\b|barrels? (?:a|per) day\b", "b/d"), (r"barrels?\b|bbl\b", "barrels"),
          (r"gallons?\b", "gallons"), (r"tonnes?\b|tons?\b", "tonnes"), (r"dollars?\b|\$|usd\b", "$"),
          (r"pounds?\b|£|gbp\b", "£"), (r"euros?\b|€|eur\b", "€")]
_AMOUNT = re.compile(r"(?P<currency>US\$|[$£€])?(?<![\w.,])(?P<number>\d+(?:,\d{3})*(?:\.\d+)?)(?![\w.]\w|,\d)"
                     r"(?: ?(?P<scale>thousand|million|billion|trillion)\b)?"
                     r"(?: ?(?P<unit>" + "|".join(f"(?:{pattern})" for pattern, _ in _AFTER) + r"))?", re.I)
_LINK = re.compile(r"^ ?(?:to|and|-|or) ?(?:US\$|[$£€])?$", re.I)


def plain(text):
    """The text as the quote check compares it, with "U.S." as "US", a season's two years whole ("2025-2026") and a unit
    written onto its number set apart ("5GW" as "5 GW")."""
    text = comparable(text)
    text = re.sub(r"\b([A-Z])\.([A-Z])\.(?:([A-Z])\.)?", lambda m: "".join(g or "" for g in m.groups()), text)
    text = re.sub(r"\bmillion British thermal units?\b", "MMBtu", text, flags=re.I)
    text = _SEASON.sub(_season, text)
    return re.sub(r"\b(\d+(?:\.\d+)?)(gw|mw|kw|twh|gwh|mwh|kwh|bcf|tcf|bbl)\b", r"\1 \2", text, flags=re.I)


def _season(match):
    first, second = int(match["first"]), match["second"]
    if second != str(first + 1) and second != f"{(first + 1) % 100:02d}":
        return match.group()
    return f"{first}-{first + 1}"


def units_one_way(text):
    """Bcf and Tcf as their words ("3,988 billion cubic feet"), and watt-hours by their symbols ("billion kWh")."""
    text = re.sub(r"\bbcf\b", "billion cubic feet", text, flags=re.I)
    text = re.sub(r"\btcf\b", "trillion cubic feet", text, flags=re.I)
    return re.sub(r"\b(kilo|mega|giga|tera)watt-?hours?\b", lambda m: _WATT_HOURS[m[1].lower()], text, flags=re.I)


def month_of(written):
    """The month a matched name or abbreviation stands for ("Sept" is September)."""
    return next(month for month in MONTHS if month.startswith(written[:3]))


def dated_days(text):
    """[(span, (month, day, year or None))] for each date with a day in the text."""
    found = [(match.span(), (MONTHS.index(month_of(match["month"])) + 1, int(match["day"]), match["year"] and int(match["year"])))
             for pattern in _DAY_DATES for match in pattern.finditer(text)]
    return found + [(match.span(), (int(match["month"]), int(match["day"]), int(match["year"]))) for match in _ISO_DATE.finditer(text)]


def dated_months(text):
    """[(span, (month, None, year))] for each month named with its year ("March 2026"), and for every ISO date."""
    found = [(match.span(), (MONTHS.index(month_of(match["month"])) + 1, None, int(match["year"])))
             for match in _MONTH_YEAR.finditer(text)]
    return found + [(match.span(), (int(match["month"]), None, int(match["year"]))) for match in _ISO_MONTH.finditer(text)]


def amounts(text):
    """[{number, scale, unit, at, end}] for each number of a text that units_one_way() has read, the number as written. The
    currency before a number is its unit, and one with no unit takes the next one's when a range joins them ("from 3,500
    to 3,420 billion cubic feet")."""
    found = []
    for match in _AMOUNT.finditer(text):
        unit = match["currency"] and match["currency"][-1]
        if match["unit"]:
            after = next(name for pattern, name in _AFTER if re.fullmatch(pattern, match["unit"], re.I))
            unit = after if unit is None or after not in ("$", "£", "€") else unit
        found.append({"number": match["number"], "scale": (match["scale"] or "").lower() or None, "unit": unit,
                      "at": match.start("number"), "end": match.end()})
    for this, after in pairwise(found):
        if this["unit"] is None and this["scale"] is None and _LINK.match(text[this["end"]:after["at"]]):
            this["scale"], this["unit"] = after["scale"], after["unit"]
    return found
