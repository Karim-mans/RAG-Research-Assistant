"""Who published what a sentence rests on (checking.py): when a sentence may name them though its claims do not, and when
it may give the day a source was published, which no claim states.

A claim often leaves out whose source it is, so a sentence may name the publisher ("EIA said") if all of these hold:

- every claim it rests on has a source of that publisher, so what one says is never put to another's name;
- the name stands as who reports: "EIA said", "according to EIA", "EIA's report". What a source tells of others is not
  its publisher's doing: a Bank of England report that the Fed cut its rate is no "the Bank of England cut its rate".
  The outlook is EIA's own forecast, so of a claim from it "EIA forecast" and "EIA raised its forecast" may be said too;
- everyone the claims say said, forecast or did a thing is in the sentence too, so "the Bank of England said the rate
  was cut" fails for want of the Fed.

A publication ("the STEO") may be named by the first and last rule. A name that the claims do give may be used, but not
alone over numbers that are all another publisher's: with an EIA claim on Brent and a BLS claim that gasoline fell 3%,
"EIA said gasoline fell 3%" fails. Otherwise who said or did what is the checking model's to say.

The day a source was published may be given as its publisher's, whom the sentence names with it: "On 10 February, EIA
reported", "EIA said on 10 February", "EIA's 10 February story", "an EIA report published on 10 February". Given to
another publisher, to someone the source quotes, to an unnamed report or to an event ("announced" is one: a later
release tells of it too), it is held to the support. The Fed's minutes come out weeks after the meeting they record, so
their day is given only as the minutes', and that meeting may be named by its month or its last day. An outlook may be
named by the month it came out ("EIA's February outlook").
"""

from functools import lru_cache
import re

from scripts.rag_assistant.research_agent.utils.citations import contains

from .dates import MONTH, MONTHS, WEEKDAYS, dated_days, nearest_year, undated
from .wording import OPENERS

STEO = "STEO"  # the Short-Term Energy Outlook, as wording.py writes it
# The names a publisher goes by, where they are more than its own, all as wording.py writes them.
_GOES_BY = {"EIA": r"(?:US )?EIA", "BLS": r"(?:US )?BLS", "ONS": r"(?:UK )?ONS",
            "Fed Board": r"(?:US )?(?:Fed Board|Fed|FOMC)",
            "US Bureau of Economic Analysis": r"(?:US )?(?:Bureau of Economic Analysis|BEA)",
            "Bank of England Database": r"Bank of England(?: Database)?",
            "HM Treasury": r"(?:(?:HM|UK) |(?<!US ))Treasury",
            "UK Department for Energy Security and Net Zero":
                r"(?:UK )?(?:Department for Energy Security and Net Zero|DESNZ)"}
# Whom a claim credits: these publishers and others that sources often quote, wherever it names them, and any name it
# has saying or doing a thing, or owning it ("Norges Bank raised", "according to Goldman Sachs", "Norway's output").
_BODIES = [re.compile(rf"(?<![\w-])(?:{body})(?!\w)") for body in (
    *_GOES_BY.values(), "Ofgem", "House of Commons Library", "US Treasury", "IEA", "OPEC", "ECB", "IMF", "OECD",
    "World Bank", "EU Commission")]
_CAPITAL = r"[A-ZÀ-ÖØ-ÞĀ-Ž][\w&.+-]*"
_WHO = rf"(?<![\w-])(?P<who>{_CAPITAL}(?:(?: (?:of|the|for|and|de))* {_CAPITAL})*)"
_DOES = (r"(?:said|says?|told|reported|reports|wrote|noted|forecasts?|expects?|expected|projects?|projected|estimates?|"
         r"estimated|predicts?|predicted|sees|saw|warned|warns|announced|announces|agreed|approved|decided|voted|"
         r"proposed|plans|planned|ordered|imposed|banned|cuts?|raised?|raises|lowered|lowers?|holds?|held|keeps?|kept|"
         r"left|sets?|released|releases|issued|published|signed|suspended|closed|halted|resumed|bought|sold)")
_CREDITED = [re.compile(each) for each in (
    rf"{_WHO}(?:'s\b|(?: [a-z]+){{0,2}} {_DOES}\b)", rf"\b(?:by|(?i:according to)) (?:the )?{_WHO}")]
_DOCUMENT = (r"(?i:report|story|article|roundup|bulletin|release(?! of\b| from\b)|edition|statement|research briefing|"
             r"analysis|post|publication|minutes)\b")
_KIND = (r"(?i:new|latest|newest|most recent|updated|weekly|monthly|quarterly|annual|daily|short-term|online|press|news|"
         r"market|energy|natural|gas|oil|petroleum|status|storage|inflation|consumer|price|prices|monetary|policy|"
         r"statistical)")
_OFTEN = r"(?:(?:also|first|then|had) )?"
_SAID = rf"{_OFTEN}(?:reported|said|wrote|noted|stated|forecast|projected|estimated|showed|found)\b"
_SAYS = r"(?:reports|says|writes|notes|states|forecasts|projects|estimates|expects|shows?|finds|puts?|sees)\b"
_ISSUED = rf"{_OFTEN}(?:published|released|issued|posted|updated)"
_OPENS = r"(?:^|[.!?;:] )"
_ITS = r"(?i:the|an?|its|their|this) "
# Said of a source, whoever's doing or forecast it tells; "said it cut" would make it the publisher's own.
_RELAYS = (rf"{_OFTEN}(?:reported|reports|said|says|wrote|writes|noted|notes|stated|states)\b"
           r"(?!(?: that)? (?:it|its|they|their|we|our)\b)")
_FORECASTS = (r"(?:(?:now|also|still) )?(?:(?:forecasts?|projects|projected|expects|expected|estimates|estimated|predicts|"
              r"predicted|sees)\b|(?:raised|lowered|increased|reduced|cut|raises|lowers|increases|reduces|cuts|kept|left) "
              r"its (?:[\w.'-]+ ){0,8}(?:forecasts?|outlook|estimates?|projections?|expectations?)\b)")
_DATA = r"(?i:data|figures|statistics)\b"
_DATE = rf"(?:(?:{MONTH.pattern}|\d{{1,2}}(?:st|nd|rd|th)?|\d{{4}}(?:-\d\d-\d\d)?),?)"


@lru_cache
def _name_of(publisher):
    """A pattern of the names a publisher goes by, "the" and its initials in brackets included ("... (EIA)")."""
    names = _GOES_BY.get(publisher) or re.escape(publisher)
    return rf"(?<![\w-])(?:[Tt]he )?{names}(?: \({names}\))?(?![\w-])"


def _document_of(publication):
    """(what a source is called, the words that may stand before that). Only the outlook is one: another release of its
    publisher is not, and came out on another day."""
    noun = rf"(?:{_DOCUMENT}|STEO\b|(?i:outlook|forecasts?)\b)" if publication == STEO else _DOCUMENT
    return noun, rf"{re.escape(publication)}|{_KIND}" if publication else _KIND


# Naming the publisher


@lru_cache
def _reporting(publisher, publication):
    """(what may stand before a publisher's name, or its name and what follows it) where it is named as who reports."""
    name, (noun, kind) = _name_of(publisher), _document_of(publication)
    says = rf"(?:{_RELAYS}|{_FORECASTS})" if publication == STEO else _RELAYS
    return (re.compile(rf"(?:(?i:according to|(?:reported|published) by)|(?:{noun}|{_DATA}) (?:from|by)) $"),
            re.compile(rf"{name}(?:(?:,[^,]{{1,60}},)? {says}|(?:'s| {_ISSUED} {_ITS[:-1]})? "
                       rf"(?:(?:{name}|{kind}|{_DATE}) ){{0,8}}(?:{noun}|{_DATA}))"))


def named_publishers(sentence, support, tonight):
    """(spans in which a sentence names a publisher or publication of its sources and may, or is told that it may not;
    why it may not), by the rules above."""
    spans, problems = [], []
    left_out = _left_out(sentence, support, tonight)
    for named in dict.fromkeys(name for source in tonight.sources for name in (source.publisher, source.publication)):
        found = [match.span() for match in re.finditer(_name_of(named), sentence)] if named else []
        spans += found
        if not found:
            continue
        if _named_in(support, named):
            if other := _whose_numbers(sentence, named, tonight):
                problems.append(f"its numbers are from a claim of {other}'s, not {named}'s: say whose they are")
            continue
        publications = {source.publication for source in tonight.sources if source.publisher == named}
        if left_out or named not in tonight.behind_all or publications and not all(
                any(_as_reporter(sentence, start, named, each) for each in publications) for start, _ in found):
            called = sentence[slice(*found[0])]
            problems.append(f"no claim it names mentions {called}: name it only as who reported them (\"{called} said\"), "
                            "if all are from its sources, and keep everyone else they credit")
    return spans, problems


def _named_in(text, named):
    """Whether a text names a publisher, or its outlook, which is EIA's alone."""
    return re.search(_name_of(named), text) is not None or named == "EIA" and contains(text, STEO)


def _whose_numbers(sentence, named, tonight):
    """The other publisher, unnamed in the sentence, that all of its numbers are from, if there is one."""
    numbers, others = _numbers(sentence), {}
    for names, text in tonight.rests_on:
        held = numbers & _numbers(text)
        if held and (named in names or _named_in(text, named)):
            return None
        for other in names if held else ():
            others[other] = others.get(other, set()) | held
    if any(_named_in(sentence, other) for other in others):
        return None
    return next((other for other in sorted(others) if others[other] == numbers), None)


def _numbers(text):
    """The numbers of a text but for its dates and years."""
    return {each for each in re.findall(r"\d+(?:[.,]\d+)*", undated(text)) if not re.fullmatch(r"(?:19|20)\d\d", each)}


def _left_out(sentence, support, tonight):
    """Whether the sentence leaves out someone its claims credit, but for whoever published all of them."""
    for named in tonight.behind_all:
        support = re.sub(_name_of(named), "it", support)
    names = {word for pattern in _CREDITED for found in pattern.finditer(support)
             for word in re.findall(_CAPITAL, found["who"]) if word.lower() not in OPENERS and not MONTH.fullmatch(word)}
    return (any(body.search(support) and not body.search(sentence) for body in _BODIES)
            or any(not contains(sentence, name.rstrip(".")) for name in names))


def _as_reporter(sentence, start, publisher, publication):
    before, after = _reporting(publisher, publication)
    return bool(before.search(sentence[:start]) or after.match(sentence, start))


# The day a source was published


@lru_cache
def _publication_forms(publisher, publication, record):
    """(what names the source, [(what stands before the day, what stands after it)]): the ways a sentence gives a day as
    the one on which `publisher` published something. Of a meeting's later `record`, only its minutes are of that day:
    "the Fed said on 18 February" would date what the meeting decided."""
    name, (noun, kind), meeting = _name_of(publisher), _document_of(publication), ""
    if record:
        of_meeting = rf"(?: (?:of|from) (?:its|the|{name}(?:'s)?) (?:[\w-]+ ){{0,6}}meeting\b)?"
        noun, meeting = rf"[Mm]inutes\b{of_meeting}", "(?:meeting )?"
    kinds = rf"(?:(?:{name}|{kind}) ){{0,5}}"
    document = rf"(?:\b{_ITS}|{name}'s )?{kinds}{meeting}{noun}"
    said_in = rf"(?:{name}(?: {_SAID}|,) in )"
    says = rf"{document} (?:{_SAID}|put\b)|{name} {_ISSUED} {document}"
    says = rf"(?:{says}|{said_in}{document})" if record else rf"(?:{says}|{name} {_SAID}(?: in {document})?)"
    out_on = (rf",? \(?(?:(?:which|that) )?(?:(?:was|were|is|it|{name}) )?"
              r"(?:published|released|issued|posted|dated|out)")
    forms = [(rf"{says} on ", ""),
             (rf"{_OPENS}On ", rf",? {says}(?!,(?! (?:citing|quoting)\b))"),
             (rf"{said_in}?(?:\b{_ITS}|{name}'s )", rf",? {kinds}{noun}"),
             (rf"{_OPENS}In {_ITS}", rf",? {kinds}{noun},? {name}(?!')"),
             (rf"{said_in}?{document}{out_on}(?: by {name})?(?: on)? ", rf"(?: by {name})?"),
             (rf"{_OPENS}In {document}{out_on}(?: on)? ", rf",? {name}(?!')")]
    if not record:  # "the minutes of 28 January" are of a meeting; "stocks as of 10 February" are of that day
        forms += [(rf"{said_in}?{document} of ", rf"(?=[,.;:)]|$| {_SAID}| {_SAYS})"),
                  (rf"{_OPENS}In {document} of ", rf",? {name}(?!')"),
                  (rf"{_OPENS}As of ", rf",? {name} (?:forecast|projected|expected)\b")]
    return (re.compile(rf"{name}|\b{re.escape(publication)}\b" if publication else name),
            tuple((re.compile(before + "$"), re.compile("^" + after)) for before, after in forms))


_WEEKDAY = re.compile(rf"\b({'|'.join(WEEKDAYS)}),? $")


def publication_days(sentence, tonight):
    """The spans of the sentence's dated days that it gives as the day one of its sources was published, by its
    publisher's name, each with its weekday if that is the right one. A day with no year is the nearest one to tonight,
    so an old source's day needs its year."""
    found = []
    for (start, end), (month, day, year) in dated_days(sentence):
        weekday = _WEEKDAY.search(sentence[:start])
        start = weekday.start() if weekday else start
        for source in tonight.sources:
            out = source.published
            if (out and source.publisher and (out.month, out.day) == (month, day)
                    and out.year == (year or nearest_year(month, day, tonight.day))
                    and (not weekday or weekday[1] == WEEKDAYS[out.weekday()])
                    and _given_as_published(sentence[:start], sentence[end:], source)):
                found.append((start, end))
                break
    return found


def _given_as_published(before, after, source):
    named, forms = _publication_forms(source.publisher, source.publication, source.meeting is not None)
    known = source.meeting is not None and _alone(before + after, source.publisher)
    return any((first := opening.search(before)) and (last := closing.search(after))
               and (known or named.search(first.group()) or named.search(last.group())) for opening, closing in forms)


def _alone(sentence, publisher):
    """Whether a sentence names a publisher and no other body, so "its meeting" and "the minutes" are that one's."""
    others, count = re.subn(_name_of(publisher), "it", sentence)
    return count > 0 and not any(body.search(others) for body in _BODIES)


def editions(sentence, tonight):
    """The spans of the days and months by which a sentence names the meeting its minutes record ("the Fed's January
    meeting", "its 28 January meeting") or its outlook ("EIA's February outlook")."""
    found = []
    for source in tonight.sources:
        name = _name_of(source.publisher) if source.publisher else "(?!)"
        if source.meeting:
            its = r"|(?i:\b(?:its|the))" if source.publisher and _alone(sentence, source.publisher) else ""
            whose = rf"(?:{name}'s{its}) (?:(?:last|latest|most recent) )?"
            month, day = MONTHS[source.meeting.month - 1], source.meeting.day
            stated = rf"(?:{day} {month}|{month}(?: {day}\b,?)?)(?: {source.meeting.year})?"
            found += re.finditer(rf"{whose}(?P<when>{stated}) (?:policy )?meeting\b", sentence)
        if source.publication == STEO and source.published:
            stated = rf"{MONTHS[source.published.month - 1]}(?: {source.published.year})?"
            found += re.finditer(rf"\b(?P<when>{stated}) STEO\b|{name}'s (?P<then>{stated}) (?i:outlook)\b", sentence)
    return [match.span("when") if match["when"] else match.span("then") for match in found]
