"""Find the sentences in a passage that name a day and an oil or gas event, by fixed word lists. No model is used.

A day counts only when the sentence ties it to something that happened: a price reading, a stock level "as of" a day,
a week, a range of days or a day still to come is no event. The lists lean towards finding too much, since every
sentence found waits for a yes.
"""

from dataclasses import dataclass
from datetime import date, timedelta
import re

from scripts.sources.cpi import MONTH_PATTERN, MONTHS

BRENT, GAS = "BREPUUS", "NGHHUUS"  # the series codes in scripts/forecasts/series.py
TOPICS = {
    BRENT: re.compile(r"\b(?:crude|oil|petroleum|OPEC|Hormuz|refiner(?:y|ies)|Brent|Iran(?:ian)?|SPR|IEA)\b", re.I),
    GAS: re.compile(r"\b(?:natural gas|LNG|liquefied natural gas|Henry Hub|Qatar\w*)\b", re.I),
}
EVENT = re.compile(
    r"\b(?:announce[ds]?|announcement|agree[ds]?|reaffirm(?:ed|s)|signed|memorandum|declared|ruled|imposed|"
    r"sanctions?|tariffs?|embargo|waivers?|executive order|"
    r"strikes?|struck|attack(?:s|ed)?|invaded|invasion|military action|conflict|war|ceasefire|damaged?|explosion|"
    r"clos(?:ed|ure)|reopen(?:ed|ing)|halt(?:ed)?|suspended|resumed|repaired|shut(?:ting)? (?:in|down)|shut-ins?|"
    r"restarted|force majeure|first (?:\w+ )?cargo|initial cargo|completed|planned maintenance|"
    r"hurricane|winter storm|landfall|evacuated)\b", re.I)

LABEL_LENGTH = 80
# How far past the publication a day without a year may lie and still be read as one to come, not last year's.
DAYS_AHEAD = 120
# A month named before such a day sets its year only when it is older than this; a nearer one could be either side.
OLD_DAYS = 330
DAY = re.compile(rf"\b({MONTH_PATTERN}) (\d{{1,2}})(?:, (\d{{4}}))?(?![\d–-])")
_MONTH_YEAR = re.compile(rf"\b({MONTH_PATTERN}) (?:\d{{1,2}}, )?(\d{{4}})\b")

# What stands just before a day that is not the day of an event: a level, a week, a range or a price reading.
_NOT_AN_EVENT = re.compile(
    r"(?:\b(?:as of|through|until|to|from|between|and|by|ending|ended|week of|beginning|lowest since|highest since|published(?: on)?|"
    r"released(?: on| in)?|completed (?:on|before)|report on)|"
    r"(?:\d%|\$[\d.,]+\S*(?: per [\w ]+?)?(?: \([^)]*\))?) (?:on|by|at)) (?:\w+day, )?$", re.I)
_AND_EVENT = re.compile(rf"\band\b.*?{EVENT.pattern}", re.I)
# EIA's abbreviations that end in a full stop inside a sentence.
_SENTENCE_END = re.compile(r"(?<=[.!?])(?<!\bU\.S\.)(?<!\bInc\.)(?<!\bL\.P\.)(?<!\b[A-Z]\.)\s+(?=[A-Z“\"•])|\s+(?=(?:•|Note:) )")
# The header of a report page, and what a heading looks like there: a short line with no day and no end.
_HEADER = re.compile(r"U\.S\. Energy Information Administration \| Short-Term Energy Outlook \d+")
_HEADING_LENGTH = 60


@dataclass(frozen=True)
class FoundEvent:
    """One event in one sentence. year_stated is False when the year was read from the document's date."""
    day: date
    commodities: tuple[str, ...]
    quote: str
    label: str
    year_stated: bool


def sentences(text, wrapped=False):
    """The whole sentences of a text. One cut off at either end of it is left out. Paragraphs are read apart, except
    in a report page (wrapped), whose every printed line is a paragraph of its own."""
    for block in _unwrapped(text) if wrapped else text.split("\n\n"):
        for sentence in _SENTENCE_END.split(" ".join(block.split())):
            sentence = re.sub(r"^(?:•|Note:) ", "", sentence)
            if re.match(r"[A-Z“\"]", sentence) and re.search(r"[.!?][”\"]?$", sentence):
                yield sentence


def _unwrapped(page):
    """A report page's running text, its lines joined and broken where a page header or a heading stands."""
    blocks = [[]]
    lines = [line for line in page.split("\n\n") if line.strip()]
    for line, following in zip(lines, [*lines[1:], ""]):
        starts = not blocks[-1] or blocks[-1][-1].rstrip().endswith((".", "!", "?"))
        heading = (starts and len(line) < _HEADING_LENGTH and following[:1].isupper() and not DAY.search(line)
                   and not line.rstrip().endswith((".", ",", ";", ":")))
        if _HEADER.fullmatch(line.strip()) or heading:
            blocks.append([])
        else:
            blocks[-1].append(line)
    return [" ".join(block) for block in blocks]


def find_events(text, published_on, *, wrapped=False):
    """Each day in the text's sentences on which an oil or gas event happened, up to the day it was published."""
    for sentence in sentences(text, wrapped):
        commodities = tuple(code for code, topic in TOPICS.items() if topic.search(sentence))
        named = [match for match in DAY.finditer(sentence) if not _NOT_AN_EVENT.search(sentence[:match.start()])]
        if not commodities or not named:
            continue
        happened = {min(named, key=lambda day: _gap(day, event)) for event in EVENT.finditer(sentence)}
        for match in named:
            since = max((other.end() for other in DAY.finditer(sentence) if other.start() < match.start()), default=0)
            # "... on March 11 and announced a waiver on March 17": the second event's words can lie nearer the first day.
            another = since and _AND_EVENT.search(sentence, since, match.start())
            if match not in happened and not another:
                continue
            day = named_day(match, sentence, published_on)
            if day and day <= published_on:
                yield FoundEvent(day, commodities, sentence, _label(sentence, match, since), bool(match[3]))


def _label(sentence, match, since):
    """A short name for the event in EIA's words: the start of the sentence without its opening day or, for a day that
    is not the sentence's first, the clause that names it."""
    start = max(since, sentence.rfind(", ", since, match.start())) if since else 0
    text = re.sub(rf"^On {DAY.pattern} ?, ", "", sentence[start:])
    text = re.sub(r"^\W*(?:and )?", "", text).rstrip(".! ")
    if len(text) > LABEL_LENGTH:
        text = text[:LABEL_LENGTH].rpartition(" ")[0] + "…"
    return text[:1].upper() + text[1:]


def _gap(day, event):
    """The characters between a day and an event word, whichever comes first."""
    return max(day.start() - event.end(), event.start() - day.end())


def named_day(match, sentence, published_on):
    """The day a match names, or None when the calendar has no such day. Without a year it is the latest one up to
    DAYS_AHEAD after the publication or, when the sentence named an old month before it, the one nearest that."""
    month, number = MONTHS.index(match[1].capitalize()) + 1, int(match[2])
    if match[3]:
        return _day(int(match[3]), month, number)
    if earlier := _MONTH_YEAR.findall(sentence[:match.start()]):
        named = date(int(earlier[-1][1]), MONTHS.index(earlier[-1][0]) + 1, 15)
        if (published_on - named).days > OLD_DAYS:
            near = [day for year in (named.year - 1, named.year, named.year + 1) if (day := _day(year, month, number))]
            return min(near, key=lambda day: abs(day - named), default=None)
    last = published_on + timedelta(days=DAYS_AHEAD)
    return max((day for year in (last.year - 1, last.year) if (day := _day(year, month, number)) and day <= last),
               default=None)


def _day(year, month, number):
    try:
        return date(year, month, number)
    except ValueError:
        return None
