"""What code can check of a statement's own words: its numbers, units and dates against the sources it cites.

The quote check (citations.py) shows that a quote is real, not that the statement says what the source says. This one
reads every number, unit and date in a statement and looks for each in the sources it cites, without a model call. It
looks in the whole cited passage, not only the quote, since a statement often gives a true figure that its short quote
leaves out and the page shows the reader the passage; but a statement that gives figures, none of them its quotes', fails.

A number is held when a source gives it, gives it in another scale or size of its unit (2,089 Bcf and 2.1 Tcf, 42 cents
and $0.42), gives a value that rounds to it, or writes it in words ("Four members", "3-1/2 percent"). It is also held
when it is the difference between two numbers of the statement and its quotes, or how far apart they are in percent,
since answers compare figures. A number beside a unit must have that unit in the source too; only a table's number may
stand without one, since a table keeps it in a heading, which code does not read. A month with its year may stand in
the source without one ("In March, prices rose"), and then takes a year that fits the source's own date.

A quarter, half, season or year in short ("3Q26", "2H26", "FY26/27", "winter 26/27", "2027E") is read as the period it
names, by rules for any quarter and year (_PERIODS), in a statement and in its sources alike. So another year's short
form fails as another year does.

The sources are the cited ones alone. The question supports nothing, since a visitor may write a false figure into it, and
another statement of the answer only what problems() says.

It checks presence, not meaning. It cannot see a rise written as a fall, a number put on the wrong subject, one number
of the passage in another's place, or a reason the source does not give. Where unsure it lets the statement stand.
"""

from dataclasses import dataclass, field, replace
from decimal import ROUND_HALF_DOWN, ROUND_HALF_UP, Decimal, InvalidOperation
from itertools import permutations
import re
import unicodedata

from scripts.indexing.summaries import split_summary
from scripts.retrieval import refs
from scripts.security_patterns import redact_pii
from scripts.sources.cpi import MONTHS

from .amounts import amounts, dated_days, dated_months, month_of, plain, units_one_way
from .figures import FIGURE_TYPE, is_figure_ref

# The kinds of evidence whose numbers may have their unit in a heading.
TABLES = {"pdf_table", "html_table", "workbook", "workbook_cells", FIGURE_TYPE}

# The sizes of one kind of unit, as (kind, how many of the smallest); any other unit is a kind of its own.
_KINDS = {"cents": ("$", Decimal("0.01")), "euro cents": ("€", Decimal("0.01")), "pence": ("£", Decimal("0.01")),
          "kWh": ("energy", Decimal(1)), "MWh": ("energy", Decimal(10) ** 3), "GWh": ("energy", Decimal(10) ** 6),
          "TWh": ("energy", Decimal(10) ** 9),
          "kW": ("power", Decimal(1)), "MW": ("power", Decimal(10) ** 3), "GW": ("power", Decimal(10) ** 6),
          # Sources and answers both write a change in a rate either way.
          "percentage points": ("%", Decimal(1))}
_SCALES = {None: Decimal(1), "thousand": Decimal(10) ** 3, "million": Decimal(10) ** 6, "billion": Decimal(10) ** 9,
           "trillion": Decimal(10) ** 12}
# What a table's number may have to be multiplied by: its heading may name a scale ("thousand barrels per day").
_HEADING_SCALES = [Decimal(10) ** power for power in (0, 3, -3, 6, -6)]

_COUNTS = {word: n for n, word in enumerate(("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
                                             "ten", "eleven", "twelve"))}
_COUNT = re.compile(rf"\b(?:{'|'.join(_COUNTS)})\b", re.I)
_UNIT = (r"(?:bcf|tcf|per ?cent|percentage|(?:euro[- ]?)?cents?|dollars?|pence|thousand|million|billion|trillion|barrels?|b/d|[kmgt]wh?|"
         r"(?:kilo|mega|giga|tera)watt(?:-?hour)?s?)\b")
_COUNTED = re.compile(rf"\b({'|'.join(_COUNTS)})[ -](?={_UNIT})", re.I)
# "from 12 GW in 2023 to 24 GW": no season, though plain() would read one in "2023 to 24".
_YEAR_TO = re.compile(rf"\b(\d{{4}})(?= to \d{{2}} ?(?:%|{_UNIT}))", re.I)
_JOINED = re.compile(rf"(?<=\d)-(?={_UNIT})", re.I)
# Shares and changes that sources write in words, in percent.
_SHARES = [(re.compile(pattern, re.I), percent) for pattern, percent in (
    (r"\bhal(?:f|ves|ved?|ving)\b", 50), (r"\b(?:doubl(?:e[ds]?|ing)|twice|twofold)\b", 100), (r"\btripled?\b", 200),
    (r"\bthree[- ]quarters\b", 75), (r"\bquarter\b", 25), (r"\btwo[- ]thirds\b", 67), (r"\bthird\b", 33),
    (r"\bfifth\b", 20), (r"\btenth\b", 10), (r"\b(?:unchanged|flat|no change|did not change|stable|removed|abolished|scrapped)\b", 0))]
# Fractions as the Federal Reserve writes rates: "3-1/2 to 3-3/4 percent", "1/4 percentage point", "a quarter point".
_VULGAR = re.compile(r"(\d*)([\u00bc-\u00be\u215b-\u215e])")
_FRACTION = re.compile(r"(?<![\d.,/])(?:(\d{1,2})[- ])?([1357])/([248])(?![\d/])")
_PART_POINT = re.compile(r"\b(half|quarter)(?: of)?(?: an?)?[- ](?:percentage[- ])?point", re.I)
_BASIS_POINTS = re.compile(r"(\d+(?:\.\d+)?)[- ]?(?:basis[- ]points?|bps?)\b")  # "in 2025 BP cut output" is the company
# A footnote's star between a figure and its unit, units as tables and answers shorten them, a month as EIA's workbooks
# write it ("202609"), and names that hold a number.
_SHORT = [(re.compile(pattern), whole) for pattern, whole in (
    (r"(?<=\d) ?\*+", ""), (r"(?<=\d) ?\u00a2", " cents"), (r"\bBkWh\b", "billion kWh"), (r"(?<=\d) ?bn\b", " billion"),
    (r"(?<=\d) ?tn\b", " trillion"), (r"(?<=\d)m\b", " million"), (r"(?<=\d)(?=(?:pp|ct)\b)", " "), (r"\b[Bb]arrels?-per-day\b", "barrels per day"),
    (r"\b((?:19|20)\d{2})(0[1-9]|1[0-2])\b(?![.,]\d)", r"\1-\2"), (r"\b(?:Lower|L)[ -]?48\b", "Lower"),
    (r"\bCOVID-19\b", "COVID"), (r"\bNo\. ?2\b", "distillate"), (r"\b(?:19|20)\d0s\b", "decade"))]
_WATTS = re.compile(r"\b(kilo|mega|giga|tera)watts?\b(?:[- ](h)ours?\b)?", re.I)
_HOUR = re.compile(r"\b(\d{1,2}) ?([ap])\.? ?m\b\.?", re.I)
# Three figures in a row: a table's row that a PDF page's text runs together, with its unit in a heading.
_RUN = re.compile(r"(?:-?[$£€]?\d[\d,]*(?:\.\d+)?%? ){2,}-?[$£€]?\d[\d,]*(?:\.\d+)?")
_ROUGHLY = re.compile(r"\b(?:about|around|roughly|nearly|almost|approximately|some|over|under|more than|less than|just|"
                      r"close to|near)(?: an?)? ?(?:US\$|[$£€])?$", re.I)

_YEAR = re.compile(r"(?<![\w.,$£€])(?<!\d-)(?:19|20)\d{2}(?![\w%]|[.,]\d)")
# "2020-24", or one season as plain() writes it ("2025-2026").
_SPAN = re.compile(r"\b((?:19|20)\d{2})-((?:19|20)?\d{2})\b(?!-\d)")
_MONTH = re.compile(rf"\b(?:{'|'.join(MONTHS)}|{'|'.join(m[:3] for m in MONTHS)}|Sept)\b")
# "October 28-29", "July 28 and 29", "16-17 September": both days belong to the month.
_DAY, _TO = r"(\d{1,2})(?:st|nd|rd|th)?", r"(?: ?- ?| and | to )"
_DAYS = re.compile(rf"({_MONTH.pattern}\.?) {_DAY}{_TO}{_DAY}\b|\b{_DAY}{_TO}{_DAY} ({_MONTH.pattern})")
# After what looks like a day: it is an amount ("ending March 2% below average").
_NO_DAY = re.compile(rf" ?(?:%|{_UNIT}|[$£€])|[.,]\d", re.I)
_NAMED = r"[Ww]inter|[Ss]ummer|[Ss]pring|[Aa]utumn|[Ff]all|[Ss]eason|[Yy]ear|[Qq]uarter|[Hh]alf"
_QUARTERS = {"first": 1, "second": 2, "third": 3, "fourth": 4}
_QUARTER = re.compile(r"\b(first|second|third|fourth)[- ]quarters?\b|\bQ([1-4])\b|\b([1-4])Q(?=\d|\b)", re.I)
# A quarter, a half, a financial year or a season written short with its year, for any year: "3Q26", "Q3'26", "2026Q3",
# "2H26", "FY26/27", "winter '26". An estimate's or a forecast's letter may follow the year ("3Q26E", "2027F").
_YY, _ESTIMATE = r"((?:19|20)\d{2}|\d{2})", r"[EFef]?\b"
# The periods that run from one year into the next, so may be written with both ("winter 26/27", "gas year 26-27").
_TWO_YEARS = (r"[Ww]inter|[Ss]eason|(?:[Gg]as|[Ff]inancial|[Ff]iscal|[Tt]ax|[Mm]arketing|[Ss]torage|[Hh]eating|[Cc]ontract|"
              r"[Dd]elivery|[Ww]ater) [Yy]ear")
# What follows is no unit: "this winter 26-27 GW" is an amount.
_NO_UNIT = rf"(?! ?(?:%|(?i:{_UNIT}|pp\b|points?\b|basis|tonnes?\b|mmbtu\b|therms?\b)|[$£€](?!\d))|[.,]\d)"
_PERIODS = [(re.compile(pattern), whole) for pattern, whole in (
    (rf"\b([1-4][Qq]|[12]H)(?:[/-]| ?')?{_YY}{_ESTIMATE}", lambda m: f"{m[1][1].upper()}{m[1][0]} {_year(m[2])}"),
    (rf"\b([Qq][1-4]|H[12])(?:[/-]| ?'){_YY}{_ESTIMATE}", lambda m: f"{m[1].upper()} {_year(m[2])}"),
    (rf"\b([Qq][1-4]|H[12])((?:19|20)\d{{2}}){_ESTIMATE}", lambda m: f"{m[1].upper()} {m[2]}"),
    (rf"\b{_YY}([Qq][1-4]|H[12])\b", lambda m: f"{m[2].upper()} {_year(m[1])}"),
    (r"\b([12])H\b", r"H\1"),
    (rf"\b([FC]Y)[ -]?'?{_YY}(?:[/-]{_YY})?{_ESTIMATE}{_NO_UNIT}", lambda m: f"{m[1]} {_years(m[2], m[3])}"),
    (rf"\b({_TWO_YEARS}) '?(\d{{2}})[/-](\d{{2}})\b{_NO_UNIT}",
     lambda m: f"{m[1]} {_years(m[2], m[3])}" if int(m[3]) == (int(m[2]) + 1) % 100 else m[0]),
    (rf"({_MONTH.pattern}\.?|\b(?:{_NAMED})) '{_YY}\b(?![.,]\d|%)", lambda m: f"{m[1]} {_year(m[2])}"),
    (r"\b((?:19|20)\d{2})[EFe]\b", r"\1"))]
# "Q3 26": the year, when what follows cannot be counted ("in Q3 26 projects started" is a number of projects).
_MAYBE_YEAR = re.compile(r"\b[QH][1-4] +(\d{2})\b(?=\s*(?:$|[^\w\s%]|-?\d|[QH][1-4]\b|(?:and|or|but|to|than|from|through|until|is|was|"
                         r"will|would|at|in|on|by|as|for|with|after|before|versus|vs|compared|while|when|which)\b))")
# The months a statement may name for a part of the year the source gives. "H2" with no year is hydrogen.
_PARTS = [(re.compile(pattern, re.I), months) for pattern, months in (
    (r"\bfirst half\b|\bH1\b", range(1, 7)), (r"\bsecond half\b|\bH2(?= (?:of )?(?:19|20)\d{2}\b)", range(7, 13)),
    (r"\bQ1\b", range(1, 4)), (r"\bQ2\b", range(4, 7)),
    (r"\bQ3\b", range(7, 10)), (r"\bQ4\b", range(10, 13)), (r"\bwinter\b", (10, 11, 12, 1, 2, 3)),
    (r"\bsummer\b", range(4, 10)))]
# A half of a year, which a statement may name only when its source speaks of a month in it, as for a quarter.
_HALF = re.compile(r"\b(?:(first)|second) half(?= (?:of )?(?:(?:19|20)\d{2}|(?:the|this|that|last|next) year)\b)|"
                   r"\bH(?:(1)|2)(?= (?:of )?(?:19|20)\d{2}\b)", re.I)
_FIRST_MONTHS = re.compile(r"\bfirst (\w+) months\b", re.I)
_SEASONS = r"(?:year|winter|summer|spring|fall|autumn|heating season)"
_YEAR_BEFORE = re.compile(rf"\b(?:last|previous|prior) {_SEASONS}|\byears? (?:ago|earlier|before)\b|\bthis winter", re.I)
_YEAR_AFTER = re.compile(rf"\b(?:next|coming|following) {_SEASONS}|\byears? later|\bthis winter", re.I)
_MONTH_BESIDE = re.compile(r"\b(?:last|previous|prior|next) month|\bmonth (?:earlier|before|ago|later)", re.I)
_DAY_BESIDE = re.compile(r"\b(?:next|following|previous) day|\bday (?:earlier|before|later|after)", re.I)
# A quote with more figures than this is a wide table row, whose numbers would give almost any difference.
_MOST_COMPARED = 12
# With more numbers than this, a statement is a list: comparing every pair would take seconds and hold almost anything.
_MOST_STATED = 30
# "2% below the average ... 4% above it": the two are added, not subtracted.
_BOTH_SIDES = re.compile(r"\b(?:below|under|less|fewer)\b.*\b(?:above|over|more)\b|\b(?:above|over|more)\b.*\b(?:below|under|less|fewer)\b", re.I | re.S)
_SHARE_OF = re.compile(r" of\b")
# "£1,720 a year, or about £143 a month": a year's figure over its months or quarters.
_PART_YEARS = [(re.compile(r"\b(?:a|per|each) month\b|\bmonthly\b", re.I), 12),
               (re.compile(r"\b(?:three|3)[- ]months?\b|\b(?:a|per|each) quarter\b|\bquarterly\b", re.I), 4)]
# "voted 8-1", which is nine members.
_VOTE = re.compile(r"\b(?:majority of|voted(?: by)?|vote was(?: only)?|vote of) (\d{1,2})(?:-| to )(\d{1,2})\b")
# "As of 19 November 2026": the day the answer speaks from, not one its source must give.
_AS_OF = re.compile(r"\bas (?:of|at)\b[^.;,]{0,30}$|\bcut-?off(?: date)?(?: of|,)? $", re.I)
_MONTH_END = re.compile(r"\bend[- ](?:of[- ])?|\blate\b", re.I)


def _year(written):
    """A year's four digits: "26" is 2026 and "98" is 1998."""
    return int(written) + (0 if len(written) == 4 else 2000 if int(written) < 70 else 1900)


def _years(first, second=None):
    """One year, or the span of two ("26", "27" is "2026-2027")."""
    return f"{_year(first)}-{_year(second)}" if second else f"{_year(first)}"


def maybe_years(text):
    """[(span, year)] of the two digits after a quarter or a half that may be its year ("Q3 26"), in a written_out() text."""
    return [(match.span(1), _year(match[1])) for match in _MAYBE_YEAR.finditer(text) if not _NO_DAY.match(text, match.end())]


def written_out(text):
    """Text as this check reads it: plain(), with each unit, fraction, clock time, quarter and short year written one way."""
    text = _VULGAR.sub(lambda m: str(int(m[1] or 0) + Decimal(str(unicodedata.numeric(m[2])))), text)
    for short, whole in _SHORT:
        text = short.sub(whole, text)
    text = _BASIS_POINTS.sub(lambda m: f"{Decimal(m[1]) / 100} percentage points", text)
    text = plain(_YEAR_TO.sub(r"\1,", text))
    for short, whole in _PERIODS:
        text = short.sub(whole, text)
    text = units_one_way(_JOINED.sub(" ", text))
    text = _WATTS.sub(lambda m: {"kilo": "kW", "mega": "MW", "giga": "GW", "tera": "TW"}[m[1].lower()] + (m[2] or "").lower(), text)
    text = _HOUR.sub(lambda m: f"{m[1]} {m[2].lower()}m", re.sub(r"\b(\d{1,2}):00\b", r"\1", text))
    text = _FRACTION.sub(lambda m: str(int(m[1] or 0) + Decimal(m[2]) / Decimal(m[3])), text)
    text = _PART_POINT.sub(lambda m: f"{'0.5' if m[1].lower() == 'half' else '0.25'} percentage point", text)
    text = _COUNTED.sub(lambda m: f"{_COUNTS[m[1].lower()]} ", text)
    return _QUARTER.sub(lambda m: f"Q{_QUARTERS[m[1].lower()] if m[1] else m[2] or m[3]} ", text)


@dataclass(frozen=True)
class Number:
    """A number of a text, with its unit. `heading` marks one with no unit beside it that a table's heading may name."""
    value: Decimal
    unit: str | None = None
    scale: str | None = None
    heading: bool = False
    roughly: bool = False  # written after "about", "nearly" and the like
    at: int = 0
    end: int = 0

    @property
    def kind(self):
        return _KINDS.get(self.unit, (self.unit,))[0]

    @property
    def size(self):
        return _KINDS.get(self.unit, (None, Decimal(1)))[1] * _SCALES[self.scale]

    @property
    def bare(self):
        return self.unit is None and self.scale is None


@dataclass
class Support:
    """What a statement's sources give: their numbers, and their days, months and years."""
    numbers: list[Number]
    days: set = field(default_factory=set)  # (month, day, year or None)
    months: set = field(default_factory=set)  # (month, year or None)
    years: set = field(default_factory=set)
    lone_years: set = field(default_factory=set)  # the years given on their own, with no month
    ends: bool = False  # they speak of the end of a month
    dated: list = field(default_factory=list)  # (year, month) of each source's own dates

    def fits(self, month, year):
        """True when a month the sources name without its year may be this year's: a year they give on its own, or the
        month last before or next after a source's own date."""
        return year in self.lone_years or any(year in (y - (month > m), y + (month < m)) for y, m in self.dated)

    def has_day(self, month, day, year):
        last = day in ((28, 29) if month == 2 else (30,) if month in (4, 6, 9, 11) else (31,))
        return last and self.ends and self.has_month(month, year) or any(
            m == month and d == day and (year in (None, y) or (y is None and self.fits(month, year))) for m, d, y in self.days)

    def has_month(self, month, year):
        # "from May and June 2022 to 4.9 GW in 2025" also gives May 2025.
        return any(m == month and (year in (None, y) or year in self.lone_years or (y is None and self.fits(month, year)))
                   for m, y in self.months)


def is_row(quote):
    """True for a quoted table row or cell ("All items | 3.1", "Median / 2026 / 2.3")."""
    return "|" in quote or " / " in quote


def within(at, spans):
    return any(start <= at < end for start, end in spans)


def numbers_of(text, table=False):
    """The Numbers of a written_out() text."""
    rows = [match.span() for match in _RUN.finditer(text)]
    found = []
    for each in amounts(text):
        if len(each["number"]) > 20:  # an ID, not an amount
            continue
        at, bare = each["at"], not (each["unit"] or each["scale"])
        found.append(Number(Decimal(each["number"].replace(",", "")), each["unit"], each["scale"],
                            bare and (table or within(at, rows)),
                            _ROUGHLY.search(text[max(0, at - 30):at]) is not None, at, each["end"]))
    return found


def days_of(text):
    """{span: [(month, day, year or None), ...]}, a range or pair of days under one span."""
    found = {}
    for match in _DAYS.finditer(text):
        name, days = (match[1], match.group(2, 3)) if match[1] else (match[6], match.group(4, 5))
        if not _NO_DAY.match(text, match.end()):
            found[match.span()] = [(MONTHS.index(month_of(name)) + 1, int(day), None) for day in days]
    pairs = list(found)
    for (start, end), date in dated_days(text):
        if not within(start, pairs) and not _NO_DAY.match(text, end):
            found.setdefault((start, end), []).append(date)
    return found


def months_of(text):
    """[(span, (month, year or None))]: each month named, with its year when it has one."""
    dated = [(span, (month, year)) for span, (month, _, year) in dated_months(text) + dated_days(text)]
    held = [span for span, _ in dated]
    return dated + [(match.span(), (MONTHS.index(month_of(match.group())) + 1, None)) for match in _MONTH.finditer(text)
                    if not within(match.start(), held)]


def years_of(text):
    years = {int(match.group()) for match in _YEAR.finditer(text)}
    for match in _SPAN.finditer(text):
        first, last = int(match[1]), int(match[1][:4 - len(match[2])] + match[2])
        if first < last <= first + 30:
            years |= set(range(first, last + 1))
    return years


def support(sources, quotes=(), today=None):
    """The Support of source records (passages and checked figures). "Last month" and "last year" are read from the day a
    source was published and the month it reports on. `today` (YYYY-MM-DD) may be named too ("As of 6 June")."""
    texts, dates = {True: [], False: []}, []
    for source in sources:
        # A document's summary is written by a model, so it supports nothing.
        texts[source.get("evidence_type") in TABLES] += [split_summary(source["text"])[0], source.get("table_title") or ""]
        texts[False] += [source.get("title") or "", source.get("locator") or ""]
        dates += [str(source[key]) for key in ("reference_period", "published_on") if source.get(key)]
    for quote in quotes:  # each was found in its source
        texts[is_row(quote)].append(quote)
    prose, tables = (written_out(" \n ".join(part)) for part in ([*texts[False], *dates], texts[True]))
    whole = f"{prose} \n {tables}"
    held = Support(numbers_of(prose) + numbers_of(tables, table=True))
    held.numbers += [Number(Decimal(_COUNTS[match.group().lower()])) for match in _COUNT.finditer(whole)]
    held.numbers.append(Number(Decimal(12)))  # "over the 12 months to March", for what a table calls yearly
    held.numbers += [Number(Decimal(percent), "%") for words, percent in _SHARES if words.search(whole)]
    held.numbers += [Number(Decimal(int(match[1]) + int(match[2]))) for match in _VOTE.finditer(whole)]
    held.days = {date for days in days_of(whole).values() for date in days}
    months = months_of(whole)
    held.months = {month for _, month in months}
    for part, named in _PARTS:
        held.months |= {(month, None) for month in named} if part.search(whole) else set()
    for match in _FIRST_MONTHS.finditer(whole):
        count = int(match[1]) if match[1].isdecimal() else _COUNTS.get(match[1].lower(), 0)
        held.months |= {(month, None) for month in range(1, min(count, 12) + 1)}
    held.dated = [(int(date[:4]), int(date[5:7])) for date in dates if re.match(r"\d{4}-\d{2}", date)]
    held.lone_years = years_of(without([span for span, _ in months], whole))
    for beside, step in ((_YEAR_BEFORE, -1), (_YEAR_AFTER, 1)):
        if beside.search(whole):
            held.lone_years |= {year + step for year, _ in held.dated}
    held.ends = _MONTH_END.search(whole) is not None
    held.years = years_of(whole) | held.lone_years | {year for _, year in maybe_years(whole)}
    if _MONTH_BESIDE.search(whole):
        beside = [divmod(year * 12 + month - 1 + step, 12) for year, month in held.dated for step in (-1, 1)]
        held.months |= {(month + 1, year) for year, month in beside}
    if _DAY_BESIDE.search(whole):
        held.days |= {(month, day + step, year) for month, day, year in held.days for step in (-1, 1)}
    if today:
        year, month, day = map(int, today.split("-"))
        held.days.add((month, day, year))
        held.months.add((month, year))
        held.years.add(year)
    return held


def without(spans, text):
    for start, end in set(spans):
        text = text[:start] + " " * (end - start) + text[end:]
    return text


def rounds_to(given, shown, roughly=False):
    """True when `given` is `shown` or rounds to it at the decimals shown, a half going either way. A whole number may
    not be more than 5% away ("4%" is not 4.25%), unless it is only roughly given ("about 4%", "nearly 4,000"), which
    also rounds it at its last digit that is not zero."""
    if given == shown or shown == 0:
        return given == shown
    if shown == shown.to_integral_value() and not roughly and abs(given - shown) > given / 20:
        return False
    places = Decimal(1).scaleb((shown.normalize() if roughly else shown).as_tuple().exponent)
    try:
        return any((given / places).quantize(Decimal(1), half) * places == shown for half in (ROUND_HALF_UP, ROUND_HALF_DOWN))
    except InvalidOperation:  # more digits than a decimal keeps
        return False


def gives(held, written):
    """True when a number of the sources is a number of the statement, in the same kind of unit."""
    # A source in euros often says only "five cents", which an answer calls euro cents, or the other way round.
    cents = {held.unit, written.unit} == {"cents", "euro cents"}
    if held.kind and written.kind and held.kind != written.kind and not cents or written.scale and held.kind == "%":
        return False
    if held.bare and not written.bare and not held.heading:
        return False
    ratios = [held.size / written.size]
    if held.heading and not written.bare:
        ratios += [scale * (100 if written.unit in ("cents", "euro cents", "pence") else 1) for scale in _HEADING_SCALES]
    elif not (held.kind and written.kind):
        ratios.append(Decimal(1))  # "from 1,811 to 3,900 Bcf"
    return any(rounds_to(held.value * ratio, written.value, written.roughly) for ratio in ratios)


def compares(written, pool, text=""):
    """True when the number is the difference between two of the pool's, or how far apart they are in percent. It may be
    their sum when it has three digits or more ("$3.15, down 17 cents from $3.32") or the statement (`text`) has one
    above and one below, "72% of" one as a share of the other, and a yearly one's part for a month or a quarter."""
    digits = len(written.value.normalize().as_tuple().digits)
    added, share = digits > 2 or _BOTH_SIDES.search(text) is not None, _SHARE_OF.match(text, written.end) is not None
    if written.kind != "%" and any(gives(replace(one, value=one.value / parts), written) for words, parts in _PART_YEARS
                                   if words.search(text) for one in pool):
        return True
    for one, other in permutations(pool, 2):
        if one.kind and other.kind and one.kind != other.kind:
            continue
        a, b = (each.value * (beside.size if each.bare else each.size) for each, beside in ((one, other), (other, one)))
        kind, size = one.kind or other.kind, max(one.size, other.size) if written.bare else written.size
        if written.kind is None or kind in (None, written.kind):
            if any(each > 0 and rounds_to(each / size, written.value, written.roughly) for each in (a - b, a + b if added else 0)):
                return True
        if written.kind == "%" and b:
            parts = [abs(a - b) / b] * (kind != "%") + [a / b] * share
            if any(rounds_to(each * 100, written.value, written.roughly) for each in parts):
                return True
    return False


def problems(statement, quotes, held, passed=()):
    """The numbers, units and dates of a statement that its sources do not give, as written_out() has them; an empty
    list passes. `held` is the support() of the sources it cites, and `quotes` what it quotes from them. `passed` are the
    answer's statements that passed: a month named without a year may come from them ("unlike the June peak"), and, when
    the statement quotes no figure, a number ("so there is no October rate to compare with September's 3.0%")."""
    text = written_out(statement)
    others = [written_out(each) for each in passed]
    missing, read = [], []
    for span, dates in days_of(text).items():
        read.append(span)
        spoken = _AS_OF.search(text[:span[0]]) and all(year and (year, month) >= max(held.dated, default=(0, 0))
                                                       for month, _, year in dates)
        if not spoken and not any(held.has_day(*date) for date in dates):  # one day of a two-day meeting places it
            missing.append(text[slice(*span)])
    for span, date in months_of(text):
        if not within(span[0], read):
            read.append(span)
            if not held.has_month(*date) and not (date[1] is None and any(date[0] == month for each in others
                                                                          for _, (month, _) in months_of(each))):
                missing.append(text[slice(*span)])
    for match in _QUARTER.finditer(text):
        read.append(match.span())
        last = 3 * int(match[2])
        if not any(held.has_month(month, None) for month in (last - 2, last - 1, last)):
            missing.append(f"Q{match[2]}")
    for match in _HALF.finditer(text):
        months = range(1, 7) if match[1] or match[2] else range(7, 13)
        if not any(held.has_month(month, None) for month in months):
            missing.append(match.group())
    for pattern in (_SPAN, _YEAR):
        for match in pattern.finditer(text):
            if not within(match.start(), read):
                read.append(match.span())
                if not years_of(match.group()) & held.years:  # either year places a season ("last winter")
                    missing.append(match.group())
    read += [span for span, year in maybe_years(text) if year in held.years]
    written = [each for each in numbers_of(text) if not within(each.at, read)]
    # A quoted sentence's number with no unit is no amount to compare (a vote of "7-2"); a table row's may be.
    quoted = [each for quote in quotes for each in numbers_of(written_out(quote), table=is_row(quote)) if each.unit or each.heading]
    pool = list(quoted) if len(quoted) <= _MOST_COMPARED else []
    numbers = held.numbers + ([] if quoted else [number for each in others for number in numbers_of(each)])
    unknown = []
    for each in written:
        (pool if any(gives(one, each) for one in numbers) else unknown).append(each)
    for _ in range(2):  # a difference may itself be compared or rounded ("2,089 Bcf, or roughly 2.1 Tcf")
        for each in list(unknown):
            if len(pool) <= _MOST_STATED and compares(each, pool, text) or any(gives(one, each) for one in pool):
                pool.append(each)
                unknown.remove(each)
    missing += [text[each.at - (text[:each.at].endswith(("$", "£", "€"))):each.end].strip() for each in unknown]
    if not missing:
        # Of the units both use, one figure at least must be the quotes'.
        kinds = {each.kind for each in written if each.kind} & {each.kind for each in quoted}
        stated = [replace(each, roughly=True) for each in written if each.kind in kinds]
        if kinds and not any(any(gives(one, each) for one in quoted) or compares(each, quoted, text) for each in stated):
            missing.append("its figures, which its quotes do not give")
    return list(dict.fromkeys(missing))


def sources_of(claim, evidence):
    """The records a claim cites, with what was read around them (a passage's neighbouring paragraphs, its whole table)
    and the run's checked figures, which the page shows above the answer."""
    cited = [ref for c in claim["citations"] for ref in
             (c["ref"], *(refs.expansion_ref(c["ref"], kind) for kind in (refs.CONTEXT, refs.TABLE)))]
    cited += [ref for ref in evidence if is_figure_ref(ref)]
    return [evidence[ref] for ref in dict.fromkeys(cited) if ref in evidence]


def held_claims(cited, evidence, today=None):
    """The cited answer without the claims whose numbers, units or dates their sources do not give (see problems()), and
    the claims left out: [{"statement", "missing"}]. `evidence` is what the run read, by ref, and `today` its date."""
    missing, passed = {}, []
    for again in (False, True):  # a statement may lean on another that passed, wherever it stands
        for n, claim in enumerate(cited.claims):
            if not again or missing[n]:
                quotes = [c["quote"] for c in claim["citations"]]
                missing[n] = problems(claim["statement"], quotes, support(sources_of(claim, evidence), quotes, today), passed)
        passed = [claim["statement"] for n, claim in enumerate(cited.claims) if not missing[n]]
    kept = [claim for n, claim in enumerate(cited.claims) if not missing[n]]
    left_out = [{"statement": redact_pii(claim["statement"]), "missing": [redact_pii(each) for each in missing[n]]}
                for n, claim in enumerate(cited.claims) if missing[n]]
    still = {c["ref"] for claim in kept for c in claim["citations"]}
    return replace(cited, claims=kept, sources={ref: s for ref, s in cited.sources.items() if ref in still}), left_out
