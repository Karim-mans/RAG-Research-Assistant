"""The dates a sentence states against those its claims and figures hold (checking.py).

A dated day must be a dated day of the support, and a month with its year one of its months. A year the support does not
give a day ("July 29") may be added only if the support names that year, or if that day of that year is the nearest to
when a source was published. A word that places a thing by tonight ("today", "this week", "last month", "next year")
stands for the days it means on the night the briefing is for, and one of the support's dates must fall in them; the
support's own such words are read by when its sources were published, so what a source of November calls "this month" is
"last month" in December. "Latest" needs such a word in the support, or something new tonight.

The day a source was published may be given as that, though no claim states it: "On 10 February, EIA reported", "EIA
said on 10 February", "its 10 February story", "a roundup published on 10 February" (publication_days). Only its
publisher says so on that day: the same day given to an event, or to what someone else said, is held to the support.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from functools import lru_cache
import re

MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")
ABBREVIATIONS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sept?", "Oct", "Nov", "Dec")
# A month as a sentence writes it: its whole name or its abbreviation, in capitals, so "market", "declined" and the
# verb "may" are no month.
MONTH = re.compile(rf"\b(?:{'|'.join(MONTHS)}|{'|'.join(ABBREVIATIONS)})\b")
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def month_of(written):
    """The month a matched name or abbreviation stands for ("Sept" is September)."""
    return next(month for month in MONTHS if month.startswith(written[:3]))


def has_month(month, support):
    """True when the support names the month, in words or in an ISO date (2026-12-12 is December)."""
    number = MONTHS.index(month) + 1
    return (any(month_of(found.group()) == month for found in MONTH.finditer(support))
            or re.search(rf"\b\d{{4}}-{number:02d}\b", support) is not None)


# Dates with a day: "December 5", "5 December", "December 5, 2026" and ISO "2026-12-05". A sentence's dated day must be
# a dated day of its support, so a day is never read as an amount, nor an amount as a day: a number right after a month
# is no day when it goes on ("March 3.5%") or counts something ("the March 5 year average", as wording.py writes
# "five-year"), while "December 5 day-ahead prices" still gives a day.
_MONTH_WORD = rf"(?:{'|'.join(MONTHS)}|{'|'.join(ABBREVIATIONS)})\.?"
_NO_COUNT = (r"(?![.,]\d| ?%| (?:percentage points?|basis points?|cents?|pence|thousand|million|billion|trillion|years?|"
             r"months?|weeks?|days?|hours?|MMBtu|[kMGT]Wh?|[BT]cf)\b(?!-| ahead\b))")
_DAY_DATES = (re.compile(rf"\b(?P<month>{_MONTH_WORD}) (?P<day>\d{{1,2}})(?:st|nd|rd|th)?\b{_NO_COUNT}"
                         r"(?:,? (?P<year>\d{4})\b)?"),
              re.compile(rf"\b(?P<day>\d{{1,2}})(?:st|nd|rd|th)? (?P<month>{_MONTH_WORD})(?: (?P<year>\d{{4}})\b)?"))
# Only months 01 to 12 are months: a season such as "2025-26" is two years, not month 26.
_MONTH_NUMBER = r"(?P<month>0[1-9]|1[0-2])"
ISO_DATE = re.compile(rf"\b(?P<year>\d{{4}})-{_MONTH_NUMBER}-(?P<day>\d{{2}})\b")


def dated_days(text):
    """[(span, (month, day, year or None))] for each date with a day in the text."""
    found = []
    for pattern in _DAY_DATES:
        for match in pattern.finditer(text):
            month = MONTHS.index(month_of(match["month"])) + 1
            found.append((match.span(), (month, int(match["day"]), match["year"] and int(match["year"]))))
    for match in ISO_DATE.finditer(text):
        found.append((match.span(), (int(match["month"]), int(match["day"]), int(match["year"]))))
    return found


_MONTH_YEAR = re.compile(rf"\b(?P<month>{_MONTH_WORD}) (?P<year>\d{{4}})\b")
_ISO_MONTH = re.compile(rf"\b(?P<year>\d{{4}})-{_MONTH_NUMBER}\b")


def dated_months(text):
    """[(span, (month, None, year))] for each month named with its year ("March 2026"), and for every dated day."""
    found = [(match.span(), (MONTHS.index(month_of(match["month"])) + 1, None, int(match["year"])))
             for match in _MONTH_YEAR.finditer(text)]
    found += [(match.span(), (int(match["month"]), None, int(match["year"]))) for match in _ISO_MONTH.finditer(text)]
    return found


def undated(text):
    """The text with each date's month and day left out and its year kept, so a sentence's bare number is never read
    from a date (12 rigs from 2026-12-05) while "in 2026" still finds its year."""
    taken = []
    for (start, end), (_, _, year) in sorted(dated_days(text) + dated_months(text), key=lambda found: found[0]):
        if not taken or start >= taken[-1][1]:  # one date may be read twice ("December 5, 2026" and its parts)
            taken.append((start, end, year))
    for start, end, year in reversed(taken):
        text = text[:start] + (str(year) if year else "") + text[end:]
    return text


def month_year_problem(stated, support):
    month, _, year = stated
    held = [(m, y) for _, (m, _, y) in dated_months(support) + dated_days(support)]
    if (month, year) in held:
        return None
    return f"the date {MONTHS[month - 1]} {year} is not in the claims or figures it names"


@dataclass(frozen=True)
class Tonight:
    """When a sentence is read and what it rests on: the night's day, the days its sources were published, whether any
    of it is new tonight, and the names its sources' publishers go by, as the code check reads them."""
    day: date | None = None
    published: tuple[date, ...] = ()
    new: bool = False
    publishers: tuple[str, ...] = ()


def nearest_year(month, day, published):
    """The year a day named without one falls in, as a source published on `published` means it: the nearest."""
    near = []
    for year in (published.year - 1, published.year, published.year + 1):
        try:
            near.append(date(year, month, day))
        except ValueError:  # 29 February, or no such day
            continue
    return min(near, key=lambda each: abs(each - published)).year if near else None


def date_problem(stated, support, tonight):
    """Why a dated day of a sentence, (month, day, year or None), is not one of its support's, or None."""
    month, day, year = stated
    held = [y for _, (m, d, y) in dated_days(support) if (m, d) == (month, day)]
    if held and (year is None or year in held):
        return None
    if None in held and (year in years_named(support)
                         or year in {nearest_year(month, day, each) for each in tonight.published}):
        return None
    return (f"the date {MONTHS[month - 1]} {day}{f' {year}' if year else ''} is not in the claims or figures it names"
            + (", which give that day no year" if None in held else ""))


# The official publishers' names as the code check reads them (wording.py); a claim does not say whose it is.
OFFICIAL_PUBLISHERS = ("EIA", "Fed", "Fed Board", "FOMC", "BLS", "BEA", "Bureau of Economic Analysis", "ONS", "Ofgem",
                       "Bank of England", "Bank of England Database", "HM Treasury", "Treasury",
                       "House of Commons Library", "Department for Energy Security and Net Zero", "DESNZ")
_DOCUMENT = (r"(?:report|story|article|roundup|bulletin|release(?! of\b| from\b)|outlook|STEO|edition|statement|"
             r"research briefing|analysis|post|publication|minutes)\b")
_KIND = (r"(?i:new|weekly|monthly|quarterly|annual|daily|short-term|online|press|news|market|energy|natural|gas|oil|"
         r"petroleum|status|storage|inflation|consumer|price|prices|monetary|policy|statistical)")
_SAID = (r"(?:(?:also|first|then|had) )?(?:reported|said|wrote|noted|stated|announced|published|released|issued|posted|"
         r"forecast|projected|estimated|showed|found)\b")


@lru_cache
def _publication_forms(publishers):
    """[(what stands before the day, what stands after it)]: the ways a sentence gives a day as the one on which one of
    `publishers` published something."""
    names = "|".join(map(re.escape, publishers))
    name = rf"(?<![\w-])(?:[Tt]he )?(?:US |UK )?(?:{names})(?: \((?:{names})\))?"  # "Energy Information ... (EIA)"
    kinds = rf"(?:(?:{name}|{_KIND}) ){{0,5}}"
    document = rf"(?:\b(?i:the|an?|its|their|this) |{name}'s ){kinds}{_DOCUMENT}"
    who = rf"(?:{document}|{name})"
    return tuple((re.compile(before + "$"), re.compile("^" + after)) for before, after in (
        (rf"{who} {_SAID}(?: (?:in )?{document})? on ", ""),
        (r"(?:^|[.!?;:] )On ", rf",? {who} {_SAID}(?!,)"),
        (rf"(?:\b(?i:the|an?|its|their|this)|{name}'s) ", rf",? {kinds}{_DOCUMENT}"),
        (rf"{_DOCUMENT},? \(?(?:(?:which|that) )?(?:(?:was|were|is) )?(?:published|released|issued|posted|dated)"
         rf"(?: by {name})?(?: on)? ", "")))


def publication_days(sentence, tonight):
    """The spans of the sentence's dated days that it gives as the day one of its sources was published. A day with no
    year is the nearest one to tonight, so an old source's day needs its year."""
    if not tonight.publishers:
        return []
    return [(start, end) for (start, end), (month, day, year) in dated_days(sentence)
            if any((each.month, each.day) == (month, day)
                   and each.year == (year or nearest_year(month, day, tonight.day)) for each in tonight.published)
            and any(before.search(sentence[:start]) and after.search(sentence[end:])
                    for before, after in _publication_forms(tonight.publishers))]


def years_named(text):
    return {int(found) for found in re.findall(r"\b(?:19|20)\d\d\b", undated(text))}


# "The last year" is any twelve months, not the year before this one.
_RELATIVE = re.compile(r"\b(?:(?P<day>today|tonight|yesterday|tomorrow|this (?:morning|afternoon|evening)|last night)|"
                       r"(?P<which>this|(?<!the )last|(?<!the )next) (?P<period>week|month|quarter|year))\b", re.I)
_LATEST = re.compile(r"\b(?:latest|newest|most recent)\b", re.I)


def period_of(word, day):
    """(first day, last day) of what a word such as "yesterday" or "next month" stands for on `day`."""
    if word["day"]:
        at = day + timedelta({"yesterday": -1, "last night": -1, "tomorrow": 1}.get(word["day"].lower(), 0))
        return at, at
    step = {"this": 0, "last": -1, "next": 1}[word["which"].lower()]
    period = word["period"].lower()
    if period == "week":
        monday = day - timedelta(day.weekday()) + timedelta(weeks=step)
        return monday, monday + timedelta(6)
    length = {"month": 1, "quarter": 3, "year": 12}[period]
    first = (day.year * 12 + day.month - 1) // length * length + step * length  # months since year 0
    return month_start(first), month_start(first + length) - timedelta(1)


def month_start(months):
    return date(months // 12, months % 12 + 1, 1)


def held_periods(support, tonight):
    """(first day, last day) of each day, month and year the support names. A day with no year, and a word such as
    "this week", is read by when the sources were published."""
    for _, (month, day, year) in dated_days(support):
        for each in [year] if year else {nearest_year(month, day, near) for near in tonight.published}:
            try:
                yield date(each, month, day), date(each, month, day)
            except (TypeError, ValueError):  # no such day
                continue
    for _, (month, _, year) in dated_months(support):
        yield month_start(year * 12 + month - 1), month_start(year * 12 + month) - timedelta(1)
    for year in years_named(support):
        yield date(year, 1, 1), date(year, 12, 31)
    for word in _RELATIVE.finditer(support):
        yield from (period_of(word, each) for each in tonight.published)


def relative_problems(sentence, support, tonight):
    """Why each word that places a thing by tonight does not stand, by the rules above."""
    problems, held = [], list(held_periods(support, tonight))
    for word in _RELATIVE.finditer(sentence):
        first, last = period_of(word, tonight.day) if tonight.day else (date.max, date.min)
        if not any(first <= start and end <= last for start, end in held):
            problems.append(f"the claims or figures it names give no date that is \"{word.group()}\""
                            + (f" on {tonight.day.isoformat()}" if tonight.day else "") + ": give the date they state")
    if not tonight.new and not _LATEST.search(support):
        problems += [f"\"{word.group()}\" is not in the claims or figures it names, and none of them is new tonight"
                     for word in _LATEST.finditer(sentence)]
    return problems
