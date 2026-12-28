"""Equal ways to write one thing, so the sentence check (checking.py) does not reject a true sentence for its spelling.

A sentence and the claims it rests on are both read through `one_way` first, which writes each unit, number and name
one way: "$95/b" and "$95 a barrel", "million Btu" and "MMBtu", "megawatts" and "MW", "3-3/4 percent" and "3.75%",
"six percent" and "6%", "five-year" and "5-year", "the Energy Information Administration" and "EIA", "German" and
"Germany". Only what means the same is made the same. What is wider or narrower stays apart: a sentence may say "UK"
for "Bank of England" (IMPLIED), but never "US" for "EIA", which also forecasts the world's demand.
"""

import re

from scripts.rag_assistant.research_agent.utils.citations import contains
from scripts.sources.cpi import MONTHS

_UNITS = (
    (r"\bmillion (?:Btu|British thermal units?)\b|\bmmbtu\b", "MMBtu"),
    (r"(?<=[\d$£€]) ?/ ?(?:b|bbl)\b(?!/)", " per barrel"),
    (r"\bbarrels? of (?:crude oil|crude|oil|petroleum)(?= (?:a|per) day\b)", "barrels"),
    (r"\bbpd\b", "b/d"),
    (r"\bmb/d\b", "million b/d"),
    (r"(?<=\d) ?bn\b", " billion"),
    (r"(?<=\d) ?mn\b", " million"),
    (r"([$£€]\d+(?:\.\d+)?) ?m\b", r"\1 million"),
    (r"\beuro[- ]?cents?\b", "cents"),
    (r"(?<=\d) ?bcm\b", " billion cubic metres"),
    (r"(?<=\d) ?mcm\b", " million cubic metres"),
    (r"(?<=\d) ?mmcf\b", " million cubic feet"),
    (r"(?:(?<=\d)|(?<=illion)) ?cf\b", " cubic feet"),
)
_WATTS = re.compile(r"\b(kilo|mega|giga|tera)watt(?:s?(?P<hours>[- ]?hours?)|s?)\b", re.I)
_PREFIXES = {"kilo": "k", "mega": "M", "giga": "G", "tera": "T"}

# "3-3/4 percent" and "1/4 percentage point", as the Fed writes its rate; never a date or a ratio ("1/4/2026").
_FRACTION = re.compile(r"(?<![\w/.,-])(?:(\d{1,2})[- ])?(1/2|[13]/4|[1357]/8)(?![\d/])")
_QUARTER_POINT = re.compile(r"(?<![\w-])(?:(?:an?|one)[- ](?P<a>quarter|half)(?:[- ]of an?)?(?:[- ]percentage)?[- ]point|"
                            r"(?P<b>quarter|half)(?:-(?:percentage[- ])?|(?: of)? an? (?:percentage )?)point)\b", re.I)
_HALF_OF = re.compile(r"\bhalf an? (?=(?:million|billion|trillion)\b)", re.I)

_ONES = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine")
_WORDS = {word: n for n, word in enumerate(("zero", *_ONES, "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen",
                                            "sixteen", "seventeen", "eighteen", "nineteen"))}
_TENS = {word: 10 * n for n, word in enumerate(("twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty",
                                                "ninety"), 2)}
# A number in words is written in digits where it counts a unit; elsewhere ("two records") it stays, and so does "one
# month", which a claim may give as "a month".
_COUNTED = re.compile(rf"\b(?:(?P<tens>{'|'.join(_TENS)})(?:-(?P<ones>{'|'.join(_ONES)}))?|(?P<word>{'|'.join(_WORDS)}))"
                      r"(?<!\bone(?=[- ](?:year|month|week|day)))"
                      r"(?=[- ]?(?:%|per ?cent\b|percentage points?\b|basis points?\b|cents?\b|pence\b|thousand\b|"
                      r"million\b|billion\b|trillion\b|years?\b|months?\b|weeks?\b|days?\b|MMBtu\b|[kMGT]Wh?\b))", re.I)
# Two days of one month are written whole: "28 and 29 July" is "28 July and 29 July".
_MONTH = rf"(?:{'|'.join(MONTHS)})"
_TWO_DAYS = ((re.compile(rf"\b(\d{{1,2}})( and | to |-)(\d{{1,2}}) ({_MONTH}(?: \d{{4}})?)\b"), r"\1 \4\2\3 \4"),
             (re.compile(rf"\b((?:19|20)\d\d) ({_MONTH})(?= level\b)"), r"\2 \1"),  # an outlook figure's "2026 December level"
             (re.compile(rf"\b({_MONTH}) (\d{{1,2}})( and |-)(\d{{1,2}})\b(?![.,]?\d|%)"), r"\1 \2\3\1 \4"))
_DURATION = re.compile(r"\b(\d+)-(year|month|week|day)s?\b(?!-\d)")

# Names written one way: a publisher by its initials, a country by its name wherever its adjective stands.
_US = r"(?:US |the US )?"
_NAMES = tuple((re.compile(pattern), name) for pattern, name in (
    (r"\bUnited States(?: of America)?\b|(?<!North )(?<!South )(?<!Latin )(?<!Central )\bAmerican?\b", "US"),
    (r"\bUnited Kingdom\b", "UK"),
    (r"\bGreat Britain\b|\bBritish\b", "Britain"),
    (r"\bEuropean Union\b", "EU"),
    (r"\bEuropean Commission\b", "EU Commission"),
    (r"\bEuropean Central Bank\b", "ECB"),
    (r"\bEuropean\b", "Europe"),
    (rf"{_US}\bEnergy Information Administration\b", "EIA"),
    (rf"{_US}\bBureau of Labor Statistics\b", "BLS"),
    (rf"{_US}\bFederal Reserve\b", "Fed"),
    (r"\bFederal Open Market Committee\b", "FOMC"),
    (r"\bOffice for National Statistics\b", "ONS"),
    (r"\bInternational Energy Agency\b", "IEA"),
    (r"\bShort-Term Energy Outlook\b", "STEO"),
    (r"\bUnited Arab Emirates\b", "UAE"),
    (r"\bGermans?\b", "Germany"), (r"\bFrench\b", "France"), (r"\bDutch\b", "Netherlands"),
    (r"\bItalian\b", "Italy"), (r"\bSpanish\b", "Spain"), (r"\bPolish\b", "Poland"),
    (r"\bNorwegian\b", "Norway"), (r"\bSwedish\b", "Sweden"), (r"\bDanish\b", "Denmark"),
    (r"\bAustrian\b", "Austria"), (r"\bBelgian\b", "Belgium"), (r"\bIrish\b", "Ireland"),
    (r"\bScottish\b", "Scotland"), (r"\bWelsh\b", "Wales"), (r"\bUkrainian\b", "Ukraine"),
    (r"\bRussian\b", "Russia"), (r"\bChinese\b", "China"), (r"\bJapanese\b", "Japan"), (r"\bIndian\b", "India"),
    (r"\bIranian\b", "Iran"), (r"\bIraqi\b", "Iraq"), (r"\bSaudi Arabian\b", "Saudi Arabia"),
    (r"\bCanadian\b", "Canada"), (r"\bMexican\b", "Mexico"), (r"\bBrazilian\b", "Brazil"),
    (r"\bVenezuelan\b", "Venezuela"), (r"\bNigerian\b", "Nigeria"), (r"\bLibyan\b", "Libya"),
    (r"\bAsian\b", "Asia"), (r"\bAfrican\b", "Africa"), (r"\bAustralian\b", "Australia"),
))
# A name a sentence may give when its claims have only one of these, none of which is ever about anywhere else.
IMPLIED = {"US": ("Lower 48", "Henry Hub", "BLS", "Fed", "FOMC"), "UK": ("ONS", "Bank of England"),
           "Britain": ("UK", "Ofgem", "ONS", "Bank of England"), "Europe": ("EU",), "Fed": ("FOMC",), "Committee": ("FOMC",)}

# Words a sentence may open with in capitals that are no name.
OPENERS = frozenset("""
    a an the this that these those it its they their he she we our his her in on at by for from with after before over
    under and or but as while meanwhile also still there here both each all most some many several few much more less
    fewer other others another such no not neither only even just once however yet so since because although though
    despite unless until if whether when where which who whose what why how overall separately elsewhere now today then
    last next during across between among amid against within without throughout through towards toward beyond below above
    around about nearly almost roughly approximately according compared given based combined together instead similarly
    likewise additionally furthermore moreover nevertheless nonetheless thus therefore hence previously earlier later
    recently currently following excluding including alongside half part
    annual monthly weekly daily quarterly yearly average total net gross headline core peak base real nominal seasonal
    price prices cost costs bill bills tariff tariffs rate rates interest inflation unemployment employment wages growth
    demand supply output production generation capacity storage inventories stocks imports exports consumption use
    shipments deliveries volumes flows injections withdrawals outages futures contracts spot wholesale retail benchmark
    gas oil power electricity coal crude natural energy petroleum gasoline petrol diesel fuel jet heating solar wind
    nuclear hydro hydropower renewable renewables offshore onshore batteries refinery refineries drilling rigs pipeline
    pipelines tankers grid heat weather cold warm hot mild milder colder warmer hotter temperatures winter summer spring
    autumn lower higher weaker stronger rising falling global world worldwide international domestic industrial
    commercial residential producers operators utilities households homes consumers customers companies firms businesses
    suppliers exporters importers traders analysts investors drivers policymakers officials ministers regulators
    governments markets market working winning bids data figures results revisions forecasts forecast estimates new
    electric liquefied underground gasoline-powered natural-gas minutes
    """.split())


def one_way(text):
    """The text with its units, numbers and names written one way."""
    for pattern, written in _UNITS:
        text = re.sub(pattern, written, text, flags=re.I)
    text = _WATTS.sub(lambda m: _PREFIXES[m[1].lower()] + ("Wh" if m["hours"] else "W"), text)
    text = _QUARTER_POINT.sub(lambda m: f"{'0.25' if (m['a'] or m['b']).lower() == 'quarter' else '0.5'} percentage "
                                        "points", text)
    text = _HALF_OF.sub("0.5 ", text)
    text = _FRACTION.sub(decimal_of, text)
    text = _COUNTED.sub(digits_of, text)
    text = _DURATION.sub(r"\1 \2", text)
    for pattern, written in (*_TWO_DAYS, *_NAMES):
        text = pattern.sub(written, text)
    return text


def decimal_of(match):
    top, bottom = map(int, match[2].split("/"))
    return f"{int(match[1] or 0) + top / bottom:g}"


def digits_of(match):
    if match["word"]:
        return str(_WORDS[match["word"].lower()])
    return str(_TENS[match["tens"].lower()] + (_WORDS[match["ones"].lower()] if match["ones"] else 0))


def implied(name, support):
    """Whether the support gives a name another way that can only mean it."""
    return any(contains(support, other) for other in IMPLIED.get(name, ()))


# Ranks: "the fourth-largest", "the lowest since 2022", "a record high", "for the first time". A sentence may rank a
# thing only as its support does, in this or a like word ("largest" for "biggest"), so a fourth-largest fall never
# becomes the largest and a rise never becomes a record.
_KINDS_OF_MOST = {"high": "largest biggest greatest highest strongest steepest sharpest fastest longest widest deepest "
                          "heaviest hottest warmest", "low": "lowest smallest weakest slowest shortest coldest narrowest "
                                                             "lightest mildest cheapest"}
_MOST = {word: kind for kind, words in _KINDS_OF_MOST.items() for word in words.split()}
_PLACES = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth")
_RANKED = re.compile(rf"\b(?:(?P<place>{'|'.join(_PLACES)}|\d+(?:st|nd|rd|th))[- ])?(?:(?P<most>{'|'.join(_MOST)})|"
                     r"(?<=the )(?P<amount>most|least)(?= (?:since|ever|on record)))\b", re.I)
_RECORD = re.compile(r"\b(?:(?<!on )(?<!since )records?|all-time|unprecedented|historic(?:al)?)\b"
                     r"(?: (?:\w+ ){0,2}?(?P<end>highs?|lows?)\b)?", re.I)
# What ranks a thing among all there has been: "on record", "ever", and EIA's "fourth-largest reported withdrawal".
_OF_ALL = re.compile(r"\b(?:on record|ever|in history|since records began|never before)\b", re.I)
_REPORTED = re.compile(r"est (?:\w+ )?(?:reported|recorded)\b", re.I)
_FIRST = re.compile(r"\b(?:first time|first(?: \w+)? since)\b", re.I)


def ranks(text):
    """[(words, place, high or low)] for each rank in the text; the largest is place 1."""
    found = []
    for match in _RANKED.finditer(text):
        place = (match["place"] or "first").lower()
        place = _PLACES.index(place) + 1 if place in _PLACES else int(place[:-2])
        kind = _MOST.get((match["most"] or "").lower()) or {"most": "high", "least": "low"}[match["amount"].lower()]
        found.append((match.group(), place, kind))
    return found


def records(text):
    """[(words, high, low or None)] for each claim of a record in the text."""
    return [(match.group(), (match["end"] or "").lower().removesuffix("s") or None) for match in _RECORD.finditer(text)]


def rank_problems(sentence, support):
    """Why each rank or record a sentence states is not one its support gives."""
    held, held_records = ranks(support), [kind for _, kind in records(support)]
    of_all = _OF_ALL.search(support) or _REPORTED.search(support)
    if of_all:  # "the highest on record" is a record high
        held_records += [kind for _, place, kind in held if place == 1]
    missing = [words for words, place, kind in ranks(sentence)
               if (place, kind) not in {each[1:] for each in held}
               and not (place == 1 and any(each in (kind, None) for each in held_records))]
    missing += [words for words, kind in records(sentence)
                if not any(kind is None or each in (kind, None) for each in held_records)]
    if (words := _OF_ALL.search(sentence)) and not of_all and not held_records:
        missing.append(words.group())
    if (words := _FIRST.search(sentence)) and not re.search(r"\bfirst\b", support, re.I):
        missing.append(words.group())
    return [f"\"{words}\" is not in the claims or figures it names" for words in dict.fromkeys(missing)]
