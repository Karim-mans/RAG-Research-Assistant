"""Checking: every sentence the writer wrote is checked against the claims and figures it names. An item with a sentence
they do not support is repaired once, then loses the sentences that still fail, and is dropped if no news is left.

Each item is checked in two steps, code first:

1. Code. Every number, unit, date, weekday, place and name in a sentence must appear in the claims (statement and the
   titles of what they quote) or figures it names, as the writer received them. Numbers and names are matched as the
   quote check matches them (citations.comparable and contains: whole words and numbers, whatever the typography).
   A sentence resting on an outlet's reporting also names the outlet, says when that is a roundup, names who first reported
   what is second-hand, and takes no number from it that an official claim or figure of the item states
   (outlets.problems).
   A sentence that fails fails its item, and the item goes to repair without a model call.
2. The model. One call per item gives a verdict per sentence on what code cannot see: direction (slower growth is not
   a fall), a forecast written as past or the past as a forecast, a stated cause, scope, and a doubt left out. Code
   obeys a "not supported" verdict. An answer that cannot be read, or that gives a sentence no readable verdict, is no
   verdict: the item was not checked (below), and is not sent to repair as if it had failed on what it says.

A failing item is repaired once: one call that sees only the item's sentences, the claims and figures it was written
from and the reasons it failed, and rewrites it. The repaired item is checked again by code and by the model.

If it still fails, only the failing sentences go: those that passed make a shorter item, if one of them rests on
something new tonight. Where no news is left of the repaired sentences, or the repair left none, those of the item as
written are taken. A sentence with no code problem in a version the model never saw counts as passing, but not one the
model has refused in any version. The shorter item is itself checked whole, by code and the model (version
"shortened"), since a sentence may lean on one that went, and is shortened again while it fails and tells news. An
item none of this saves is dropped.

An item is never kept unchecked: what is kept has passed, as it stands, both the code check and the model's. A version
whose text the screening holds back leaves nothing to keep, and an item that could not be checked is dropped and
recorded as unchecked with its cause: "money" when its check or repair no longer fits in checking's share of the
night's cap (money.py), "unreadable answer" when the check's or the repair's answer cannot be read (cut short, say),
"failed call" when the call fails. The items checked before it stay. Each unchecked item is a problem of the night, and
a night with no item left that lost any unchecked is capped or fails in checking (night.py), so running out of money,
unreadable answers or an outage never look like a night where nothing passed.

Both are read with units, numbers and names written one way first (wording.py): "$95/b" is "$95 a barrel", "six
percent" is "6%", "3-3/4 percent" is "3.75%", "German" is "Germany" and "the Energy Information Administration" is
"EIA". A word is a name if it has a capital, unless it is an ordinary word opening a sentence ("Annual").

An amount (a number with its unit beside it) must be one of the support's amounts. Its unit and scale are the same, or
of one kind and within 1% (759 GW for 759,180 MW, 2.4 trillion cubic feet for 2,397 Bcf, 25 basis points for 0.25
percentage points, 9 cents for $0.09). After "to" or "from" it is a level: never an amount the support puts after the
other of the two, or gives as a change ("fell 80 Bcf", "$6 lower"). After "by" it is a change: never an amount the
support gives after "to" or "from" (but for a rate in percent, which is itself a change). Its value is the support's,
or the support's rounded half up to the decimals the sentence shows (never one at an exact half, where rounding rules
disagree, and never to zero). Where the support gives the unit of a from/to comparison once ("from 1.3 million barrels
per day to 0.9 million"), both figures have it, each with its own scale. An amount with two scales ("1.1 billion
million cubic feet") fails even where a claim has it, since its source miswrote it. A dated day must be a dated day of
the support, or the day a source was published and given as its publisher's ("EIA reported on 10 February",
publishers.py), a month with its year one of its months, and a bare number is never read from a date. "Today", "this
week" or "last month" is read from the night's own day and must hold one of the support's dates (dates.py), and a rank ("the largest", "a record") must be one the support
gives (wording.py). A season ("winter 2025-26") is its two years however either side writes it. Words with digits ("Q3",
"CO2") must appear as written, and numbers, multiples and parts in words ("doubled", "nine", "tenfold", "sextupled", "by
half", "a third", "first quarter") as written or in an equal form ("a third", "one third" and "one-third"; "doubled",
"twice" and "two-fold"). A sentence may name who published a figure it rests on (EIA for an outlook cell or a value of
EIA's data API), who published its claims' source as the one that reports them (publishers.py), a country where the
support has a name that belongs to it alone ("US" for "Lower 48"), and no other name the support lacks. Where unsure,
code rejects: a true sentence it cannot match is repaired or dropped.

Code checks presence, not meaning, so some wrong numbers pass it and are left to the model: two figures with no unit,
or the same unit and range word, swapped; a value given to another edition or period than the support's; a level
written as a change without "by" ("down $3.41" where $3.41 is the new edition's figure); a figure moved to another sentence's
claim; a number with no unit taken from another quantity ("3 rigs" from "Table 3"); or a date named elsewhere in the
support. The model is told code checked only presence, and is asked about these; its verdicts are not measured here.

The checker is the same model as the writer, so it may share the writer's blind spots; the record says so, and its
verdicts are measured in the paid test on past days, not by these offline checks.
"""

from datetime import date
from decimal import Decimal
from hashlib import sha256
from itertools import chain, pairwise
import re

from scripts.daily.spend import CapReached
from scripts.rag_assistant.research_agent.utils.citations import comparable, contains
from scripts.sources.publishers import FIGURE_PUBLISHERS

from . import outlets
from .dates import (ISO_DATE, MONTH, MONTHS, WEEKDAYS, Source, Tonight, date_problem, dated_days, dated_months,
                    has_month, month_of, month_year_problem, relative_problems, undated)
from .money import cap_reached_inside
from .publishers import editions, named_publishers, publication_days
from .rounding import rounds_to
from .screening import AS_DATA, UnreadableAnswer, answered_list, for_model, model_input
from .wording import OPENERS, implied, one_way, rank_problems
from .writing import SOURCES, read_sentence, tells_news

SUPPORTED, NOT_SUPPORTED = "supported", "not_supported"
# Why an item was lost without a check, as the record names it (a test's scorer reads these).
MONEY, UNREADABLE, FAILED_CALL = "money", "unreadable answer", "failed call"
SCREENED_OUT = "screened out"

CHECK_INSTRUCTIONS = f"""You check one item of tonight's briefing. The input JSON gives its sentences, each with
the ids of the claims and figures it rests on, and those claims (statements already checked against quoted sources)
and figures (values read from the publishers' data, or worked out by code). "tonight" is the day the briefing is for;
a claim or figure with "new": false is background. Code has checked only that each number, unit, date and name appears
in them, not that it is put on the same thing.

For each sentence, say whether the claims and figures it names support what it says. It is not supported if it:
- gives another direction (a rise as a fall, slower growth or a smaller rise as a fall);
- gives a forecast or expectation as past or certain, or a past figure as a forecast;
- gives a cause they do not state;
- widens or narrows the scope (another region, period, product or group);
- credits a statement, a forecast or an action to another body than they do (a Bank of England report that the Fed cut
  its rate is no rate cut by the Bank of England);
- leaves out a doubt or condition they state (may, expected, about, preliminary, estimated);
- puts a number, unit or date on another quantity, place or period than they do (two figures swapped, a day read as
  an amount, percentage points for percent, one edition's figure given to another);
- gives an amount in words (doubled, halved, nine) that they do not give;
- dates a thing wrongly from tonight (an old event or figure as today's, this week's or the latest), or tells
  background as tonight's news;
- gives a rank or record (the largest, the lowest since 2022, the first) wider than theirs;
- points back ("it", "the increase") at something that neither it nor a sentence before it in the item names.

{SOURCES} A sentence that breaks this is not supported.

Answer with JSON only: {{"sentences": [{{"number": 1, "verdict": "{SUPPORTED}" or "{NOT_SUPPORTED}", "reason": "..."}}]}},
one entry per sentence. {AS_DATA}"""

REPAIR_INSTRUCTIONS = f"""You repair one item of tonight's briefing. The input JSON gives its sentences, the
claims and figures they may rest on, and why the item failed its check. Rewrite the item so that every sentence says
only what the claims and figures it names say: the same direction, a forecast called a forecast, no cause they do not
state, the same scope, and every doubt they state. Leave out what they cannot support. A sentence resting only on
claims with "reported_by" names that outlet, the second such sentence as much as the first ("the report" or "the same
roundup" does not name it), says "roundup" if their "reporting" is "roundup", and, if it is "roundup" or "relayed",
names who in "credits" reported it first. Each sentence names the ids of the claims and figures it rests on, from the
input only, in "rests_on" only, never in "text". A claim or figure with "new": false is background; at least one
sentence rests on one with "new": true, or the item is dropped. "tonight" is the day the briefing is for: say when a
thing happened by the date its claim or figure gives, not by "today" or "this week". {SOURCES}

Answer with JSON only: {{"sentences": [{{"text": "...", "rests_on": ["claim-1-1"]}}]}}. {AS_DATA}"""

# The most each call may write, its reasoning included, the same as picking's (picking.py says why); a real model is
# called with it, and checking's share plans with it (money.py). An answer is a few sentences, so a call costs far less
# than its most: a night of five items, each checked, repaired and checked again, fits checking's $0.020 share while
# its calls write 2,000 tokens each. One whose calls wrote 4,000 each, or whose items were often shortened (a call more
# each time), would run out earlier, and the items left would be dropped for money.
CHECK_MAX_OUTPUT_TOKENS = 4000
REPAIR_MAX_OUTPUT_TOKENS = 4000

PROMPT_VERSIONS = {name: sha256(text.encode()).hexdigest()[:16]
                   for name, text in (("checking", CHECK_INSTRUCTIONS), ("repair", REPAIR_INSTRUCTIONS))}


def same_model_note(model):
    return (f"The checker and the writer are the same model ({model}), so the checker may share the writer's blind "
            "spots. Its verdicts are measured in the paid test on past days, not by the offline tests.")


# The code check

_NUMBER = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?")
# Each unit as it may be written; a sentence's unit must appear in its support in one of these forms. "Per cent" is
# read as "%" first, so "cents" does not match it.
_PERCENT = re.compile(r"\bper ?cent\b", re.I)
# Both texts are read with cubic feet in words first (cubic_feet_in_words), as the amount check reads them.
UNITS = {"%": r"%", "percentage points": r"\bpercentage points?\b", "cents": r"\bcents?\b",
         "pence": r"\bpence\b|\d ?p\b", "cubic feet": r"\bcubic f(?:ee|oo)t\b",
         "cubic metres": r"\bcubic met(?:re|er)s?\b", "MMBtu": r"mmbtu\b", "barrels": r"\bbarrels?\b(?! (?:a|per) day)|\bbbl\b",
         "b/d": r"\bb/d\b|\bbarrels? (?:a|per) day\b", "gallons": r"\bgallons?\b",
         "basis points": r"\bbasis points?\b",
         "kWh": r"\bkwh\b", "MWh": r"\bmwh\b", "GWh": r"\bgwh\b", "TWh": r"\btwh\b", "kW": r"\bkw\b",
         "MW": r"\bmw\b", "GW": r"\bgw\b", "TW": r"\btw\b",
         "tonnes": r"\b(?:tonnes?|tons?)\b", "$": r"\$|\bdollars?\b|\busd\b", "£": r"£|\bpounds?\b|\bgbp\b",
         "€": r"€|\beuros?\b|\beur\b", "thousand": r"\bthousand\b", "million": r"\bmillion\b",
         "billion": r"\bbillion\b", "trillion": r"\btrillion\b"}
# A sentence may give in cents or pence what its support gives in dollars or pounds (9 cents for 0.09 $/MMBTU).
SMALLER = {"cents": "$", "pence": "£"}
# A capitalised word, accented letters included: a place, a publisher, a series, a person or a firm ("E.ON").
_UPPER = "A-ZÀ-ÖØ-ÞĀ-Ž"
_NAME = re.compile(rf"(?<![\w-])[{_UPPER}][\w&]*(?:\.[{_UPPER}][\w&]*)*(?:-[^\W\d][\w&]*)*(?:'s)?")
# Numbers, multiples ("tenfold"), parts ("a third", "by half") and parts of a year in words, which code cannot compare:
# each must be in the support, written as there or in an equal form (word_form; "one" alone is left out, as it is more
# often a pronoun than an amount). Multiples come first, so "two-fold" is read whole, not as "two". "And a half" is no
# part ("one and a half times", "one-and-a-half times").
_PARTS = r"(?:quarter|third|half|fifth|sixth|eighth|tenth)"
_WORD_NUMBER = re.compile(r"\b(?:(?:two|three|four|five|six|seven|eight|nine|ten|hundred|thousand)-?fold|"
                          r"zero|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|"
                          r"fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|"
                          r"sixty|seventy|eighty|ninety|hundreds?|dozens?|doubled?|doubles|doubling|halved?|halving|"
                          r"tripled?|trebled?|quadrupled?|quintupled?|sextupled?|twice|by half|"
                          rf"(?<!\band[ -])(?:an?|one)[ -]{_PARTS}|"
                          r"(?:first|second|third|fourth|final|last) (?:quarter|half))\b", re.I)


_MULTIPLES = ((r"doubl(?:ed?|es|ing)|twice", "twofold"), (r"tripled?|trebled?", "threefold"),
              (r"quadrupled?", "fourfold"), (r"quintupled?", "fivefold"), (r"sextupled?", "sixfold"),
              (r"halved?|halving", "halved"))


def word_form(text):
    """A number word written one way: "one third", "one-third" and "an eighth" as "a third" and "a eighth",
    "two-fold", "doubled" and "twice" as "twofold"."""
    text = re.sub(rf"\b(?:an?|one)[ -]({_PARTS})\b", r"a \1", text, flags=re.I)
    for pattern, form in _MULTIPLES:
        text = re.sub(rf"\b(?:{pattern})\b", form, text, flags=re.I)
    return re.sub(r"-fold\b", "fold", text)


def is_claim(entry):
    """A claim as the writer received it has a statement; a figure has only its text."""
    return "statement" in entry


def plain(text):
    """Text as the code check reads it: comparable, with dotted abbreviations closed up ("U.S." as "US"), units,
    numbers and names written one way (wording.py), and a unit written onto its number set apart ("5GW" as "5 GW")."""
    text = comparable(text)
    text = re.sub(r"\b([A-Z])\.([A-Z])\.(?:([A-Z])\.)?", lambda m: "".join(g or "" for g in m.groups()), text)
    text = _SEASON.sub(season, one_way(text))
    return re.sub(r"\b(\d+(?:\.\d+)?)(gw|mw|kw|tw|twh|gwh|mwh|kwh|bcf|tcf|bbl)\b", r"\1 \2", text, flags=re.I)


def cubic_feet_in_words(text):
    """Bcf and Tcf as their words, as the amount check reads them ("3,988 Bcf" is "3,988 billion cubic feet"), so the
    unit and name checks agree with it."""
    text = re.sub(r"\bbcf\b", "billion cubic feet", text, flags=re.I)
    return re.sub(r"\btcf\b", "trillion cubic feet", text, flags=re.I)


# A season of two years in a row ("2025-26", "2025/26", "2025 to 2026"), written one way with both years whole
# ("2025-2026") on both sides, so the support may write it differently from the sentence, and a sentence naming one of
# its years still finds it. Its second year is never read as a month.
_SEASON = re.compile(r"\b(?P<first>\d{4}) ?(?:-|/| to ) ?(?P<second>\d{4}|\d{2})\b(?!-\d)")


def season(match):
    first, second = int(match["first"]), match["second"]
    if second != str(first + 1) and second != f"{(first + 1) % 100:02d}":
        return match.group()
    return f"{first}-{first + 1}"


def support_text(rests_on, given, sources=None):
    """What a sentence may draw on: the claims' statements, and the figures' texts with their publisher's names
    (`sources` gives each figure's source id). Not the titles of the documents a claim quotes, though the writer saw
    them: a figure or name in a title is not a claim, and the check holds a sentence to its claims."""
    parts = []
    for each in rests_on:
        if is_claim(given[each]):
            parts.append(given[each]["statement"])
        else:
            # A figure's text names the data it is (an outlook's STEO cell, a move worked out by code), not always
            # who published it, so without its publisher "EIA raised its forecast" fails against EIA's own figures.
            publisher = FIGURE_PUBLISHERS.get((sources or {}).get(each))
            parts.append(given[each]["text"] + (f" ({publisher})" if publisher else ""))
    # An outlet's name is not in its claims, nor whose report it passes on, and the sentence has to give them.
    parts += dict.fromkeys(given[each]["reported_by"] for each in rests_on if given[each].get("reported_by"))
    parts += dict.fromkeys(name for each in rests_on for name in given[each].get("credits", ()))
    # Joined once plain, which writes every space alike: the break keeps two notes from being read as one comparison.
    return " \n ".join(map(plain, parts))


# Amounts: a number with its unit beside it, and the range word before it ("from 7% to 2%"). A sentence's
# amount must be an amount of its support with the same unit or one of the same kind (759 GW is 759,180 MW, 2.4 trillion
# cubic feet is 2,397 Bcf). After "to" or "from" it is a level, so it may not be an amount the support puts after the
# other word or gives as a change ("fell $6 to $68", "$6 lower"), and after "by" it is a change, so it may not be one
# the support puts after "to" or "from": "raised by $3.79" fails where the support moves "to 3.79", while "rose by 3%"
# passes against "rose 3%" or a change worked out by code. A level the support gives with neither word ("3.5% in April,
# up from 2.6% in March") may stand after either, and the model is asked about its direction. Its value must be the
# support's, or the support's rounded half up to the decimals the sentence shows (20.69682387% may be 20.7%); a value
# at an exact half, where rounding rules disagree, is not accepted.
_AFTER = [(r"percentage points?\b|pp\b", "percentage points"), (r"basis points?\b|bps?\b", "basis points"),
          (r"%|per ?cent\b", "%"), (r"cents?\b", "cents"),
          (r"pence\b|p\b", "pence"), (r"bcf\b", "Bcf"), (r"tcf\b", "Tcf"), (r"cubic f(?:ee|oo)t\b", "cubic feet"),
          (r"cubic met(?:re|er)s?\b", "cubic metres"), (r"kwh\b", "kWh"), (r"mwh\b", "MWh"), (r"gwh\b", "GWh"),
          (r"twh\b", "TWh"),
          (r"kw\b", "kW"), (r"mw\b", "MW"), (r"gw\b", "GW"), (r"tw\b", "TW"),
          (r"years?\b", "years"), (r"months?\b", "months"), (r"weeks?\b", "weeks"), (r"days?\b", "days"),
          (r"b/d\b|barrels? (?:a|per) day\b", "b/d"), (r"barrels?\b|bbl\b", "barrels"),
          (r"gallons?\b", "gallons"), (r"tonnes?\b|tons?\b", "tonnes"), (r"dollars?\b|\$|usd\b", "$"),
          (r"pounds?\b|£|gbp\b", "£"), (r"euros?\b|€|eur\b", "€"),
          # Units the sources seldom use, here so that a sentence cannot put one on a number they give another.
          (r"yuan\b|renminbi\b", "yuan"), (r"yen\b|¥", "yen"), (r"rupees?\b", "rupees"), (r"rou?bles?\b", "roubles"),
          (r"kron(?:er|or|a|e)\b", "kroner"), (r"therms?\b", "therms"), (r"lit(?:re|er)s?\b", "litres"),
          (r"km\b|kilomet(?:re|er)s?\b", "kilometres"), (r"miles?\b", "miles"), (r"hectares?\b", "hectares"),
          (r"hours?\b", "hours"), (r"minutes?\b", "minutes")]
_AMOUNT = re.compile(r"(?:\b(?P<range>to|from|by) (?:(?:about|around|nearly|almost|roughly|just|over|under) )?)?"
                     r"(?P<currency>US\$|[$£€])?(?<![\w.,])(?P<number>\d+(?:,\d{3})*(?:\.\d+)?)"
                     r"(?![\w.]\w|,\d)(?: ?(?P<scale>thousand|million|billion|trillion)\b)?"
                     r"(?: ?(?P<unit>" + "|".join(f"(?:{pattern})" for pattern, _ in _AFTER) + r"))?", re.I)
_LINK = re.compile(r"^ ?(?:to|and|-|–|or) ?(?:US\$|[$£€])?$", re.I)
_CURRENCIES = {"US$": "$", "$": "$", "£": "£", "€": "€"}
_YEAR = re.compile(r"(?:19|20)\d\d")
# A unit as so many of another, so an amount may be given in a larger or smaller one of its kind.
_KINDS = {**{f"{prefix}{unit}": (unit, 10 ** power) for unit in ("W", "Wh")
             for prefix, power in (("k", 3), ("M", 6), ("G", 9), ("T", 12))},
          "basis points": ("percentage points", Decimal("0.01"))}
_SCALES = {None: 1, "thousand": 10 ** 3, "million": 10 ** 6, "billion": 10 ** 9, "trillion": 10 ** 12}
# How far an amount in another unit or scale may be from its support's: 2.4 trillion for 2,397 billion, never 3.
_CONVERTED_WITHIN = Decimal("0.01")
# What makes an amount of the support a change, not a level: a verb before it, or a word after it.
_ABOUT = r"(?: (?:about|around|nearly|almost|roughly|some|an?|another|further|over|under|only|just|more than|less than))*"
_CHANGED = re.compile(r"\b(?:up|down|rose|risen?|rises|rising|fell|fall(?:s|en|ing)?|grew|grow(?:s|n|ing|th)?|gain\w*|los[et]\w*|"
                      r"add(?:s|ed|ing)?|cut(?:s|ting)?|increas\w+|decreas\w+|declin\w+|drop\w*|jump\w*|climb\w*|slip\w*|"
                      r"slid\w*|surg\w+|plung\w+|tumbl\w+|lower(?:s|ed|ing)?|rais\w+|trim\w*|reduc\w+|draws?|withdrawals?)"
                      rf"(?: (?:of|by))?{_ABOUT} ?$", re.I)
_BESIDE = re.compile(r"^,? (above|below)\b", re.I)  # "4% below the average" is a place to be, so it may follow "to"
_THAN_BEFORE = re.compile(r"^(?:(?: (?:per|an?) |/)\w+)?,? (?:lower|higher|less|more|fewer|below|above|increase|decrease|"
                          r"rise|fall|cut|drop|gain|decline|reduction|worked out by code)\b", re.I)
_JOINED = re.compile(r"^(?:(?: (?:per|an?) |/)\w+)?,? (?:and|or) $", re.I)

# A source often gives the unit of a comparison once: "from 1.3 million barrels per day in the March STEO to 0.9
# million", or "to 13.8 million barrels per day from 13.3 million". The second figure takes the first one's unit, and
# keeps its own scale, if it has a scale and no unit. One must follow "from" and the other "to", with nothing between
# them but the rest of the unit ("a day") and a month, a year or an edition. After the second must come a stop, a
# comma, such a date or a word that is no noun: "3 million cargoes" are no barrels. A third figure in a row shares
# nothing, nor does one that restates another ("equivalent to", "compared to"), nor a rate, which has no scale. Only the
# support is read so. A sentence is read as it stands, so this never refuses one that passed without it.
_WHEN = (rf"(?: (?:in|for|of)(?: (?:the|its|this|last|next|previous|prior|EIA's|last month's))*| (?:this|last|next))"
         rf"(?: (?:{MONTH.pattern}|{_YEAR.pattern}|STEO|Short-Term Energy Outlook|outlook|forecast|report|edition|month|"
         r"year)\b(?![-']))+| a (?:year|month|week) (?:earlier|ago)\b")
_BETWEEN_ENDS = re.compile(rf"(?: (?:a|per) day|/d)?(?:{_WHEN})*,? ")
_AFTER_ENDS = re.compile(rf"(?:{_WHEN})*(?:\s*(?:$|\n)|[.;](?!\w)|,(?! (?:or\b|(?:and )?[$£€]?\d))|"
                         r" (?:as|while|because|after|when|since|compared)\b(?!-))")
_NO_END = re.compile(r"\b(?:equivalent|equal|compared|close|or) $", re.I)
_RATES = ("%", "percentage points", "basis points")


def unit_of(written):
    return next(name for pattern, name in _AFTER if re.fullmatch(pattern, written, re.I))


def amounts(text, skip=()):
    """[(number as written, unit, range word)] for each amount in the text outside the spans in `skip`. A unit is
    (scale, unit); the currency before a number is its unit. A number with no unit of its own takes the next one's
    when a range joins them ("from 3,500 to 3,420 Bcf"), unless it is a year ("in 2025 and $61 in 2026"). `change` says
    that the text gives it as a change ("fell 80 Bcf", "$6 and $7 lower")."""
    found = []
    for match in _AMOUNT.finditer(text):
        if any(start <= match.start("number") < end for start, end in skip):
            continue
        unit = _CURRENCIES.get(match["currency"]) if match["currency"] else None
        if match["unit"]:
            after = unit_of(match["unit"])
            unit = after if unit is None or after not in ("$", "£", "€") else unit
        scale = (match["scale"] or "").lower() or None
        if unit == "Bcf":
            scale, unit = "billion", "cubic feet"
        elif unit == "Tcf":
            scale, unit = "trillion", "cubic feet"
        found.append({"number": match["number"], "scale": scale, "unit": unit, "range": (match["range"] or "").lower(),
                      "span": match.span(), "at": match.start("number"),
                      "from": match.start("currency") if match["currency"] else match.start("number"),
                      "beside": (_BESIDE.match(text[match.end():]) or [None, ""])[1].lower(),
                      "change": match["range"] is None and bool(_CHANGED.search(text[:match.start()].rstrip("- "))
                                                                or _THAN_BEFORE.match(text[match.end():]))})
    for this, after in pairwise(found):
        if (this["unit"] is None and this["scale"] is None and not _YEAR.fullmatch(this["number"])
                and _LINK.match(text[this["span"][1]:after["at"]])):
            this["scale"], this["unit"] = after["scale"], after["unit"]
    for this, after in reversed(list(pairwise(found))):
        if after["change"] and not this["range"] and _JOINED.match(text[this["span"][1]:after["span"][0]]):
            this["change"] = True
    return found


def with_shared_units(text):
    """The amounts of a support, where the second end of a comparison takes the unit its first end gives (above)."""
    found = amounts(text)
    ends = [n for n, each in enumerate(found) if each["range"] in ("to", "from")]
    shared, in_a_row = {}, False
    for first, second in pairwise(ends):
        this, after = found[first], found[second]
        compared = (this["range"] != after["range"]
                    and _BETWEEN_ENDS.fullmatch(text[this["span"][1]:after["span"][0]]) is not None)
        if (compared and not in_a_row and this["unit"] and this["unit"] not in _RATES and after["scale"]
                and not after["unit"] and not _NO_END.search(text[:this["span"][0]])
                and _AFTER_ENDS.match(text[after["span"][1]:])):
            shared[second] = this["unit"]
        in_a_row = compared
    return [{**each, "unit": shared.get(n, each["unit"])} for n, each in enumerate(found)]


def value(number):
    return Decimal(number.replace(",", ""))


def same_place(written, held, rate):
    """Whether a sentence may put an amount where it does: after "to" or "from" a level, after "by" a change. An
    inflation rate is both (`rate`): it "rose to 3.5%" where prices rose by 3.5%, and either way round."""
    if written["range"] in ("to", "from"):
        if written["beside"] and written["beside"] == held["beside"]:
            return True
        if held["range"] in ("to", "from"):
            return written["range"] == held["range"]
        return rate or not (held["change"] or held["range"] == "by")
    return written["range"] != "by" or written["unit"] == "%" or held["range"] not in ("to", "from")


def same_amount(written, held, rate=False):
    if not same_place(written, held, rate):
        return False
    shown, given = abs(value(written["number"])), abs(value(held["number"]))
    if (written["scale"], written["unit"]) == (held["scale"], held["unit"]):
        return rounds_to(given, shown)
    if written["scale"] == held["scale"] and SMALLER.get(written["unit"]) == held["unit"]:
        return rounds_to(given * 100, shown)
    (unit, size), (held_unit, held_size) = (_KINDS.get(each["unit"], (each["unit"], 1)) for each in (written, held))
    if unit != held_unit:
        return False
    converted = given * _SCALES[held["scale"]] * held_size / (_SCALES[written["scale"]] * size)
    return rounds_to(converted, shown) and abs(converted - shown) <= converted * _CONVERTED_WITHIN


def amount_problems(sentence, support, skip):
    """(why each amount of a sentence with a unit is not one of its support's, the spans of those that are). An amount
    with no unit is held to appearing in the support as written (code_problems)."""
    held = [each for each in with_shared_units(support) if each["unit"]]
    inflation = re.search(r"\binflation\b", sentence, re.I) is not None
    problems, found = [], []
    for written in amounts(sentence, skip):
        if not written["unit"]:
            continue
        if any(same_amount(written, each, inflation and written["unit"] == "%") for each in held):
            found.append(written["span"])
            continue
        as_written = sentence[written["span"][0]:written["span"][1]]
        if written["range"] == "by":
            as_written = sentence[written["from"]:written["span"][1]]  # the range word is no part of the amount
            if any(same_amount({**written, "range": ""}, each) for each in held):
                problems.append(f"the amount {as_written} after 'by' is a level in the claims or figures it names, "
                                "not a change")
                continue
        problems.append(f"the amount {as_written} is not in the claims or figures it names with that unit"
                        + (f" after '{written['range']}'" if written["range"] in ("to", "from") else ""))
    return problems, found


# Two scales on one number ("1.1 billion million cubic feet") are a slip, also where the claim repeats it from its
# source, and nothing tells which was meant.
_DOUBLED_SCALE = re.compile(r"(?:\d[\d,.]* ?)?\b(?:thousand|million|billion|trillion)[ -]"
                            r"(?:thousand|million|billion|trillion)\b", re.I)

# Words with digits that are no amount ("Q3", "3Q26", "CO2", "H2"): each must be in the support as written.
_CODE = re.compile(r"(?<![\w.])(?=\w*\d)(?=\w*[A-Za-z])\w+")


def opens(sentence, at):
    """Whether a word at `at` opens a sentence, the text's first or one after it."""
    return at == 0 or re.search(r"[.!?][\"')]? $", sentence[:at]) is not None


UNDATED = Tonight()


def code_problems(text, support, tonight=UNDATED):
    """Why a sentence fails the code check against its support text: each number, amount, unit, date, name and rank it
    states that the support does not hold, and each word that dates it by `tonight` wrongly. An empty list passes."""
    sentence = plain(text)
    problems = []
    dates = dated_days(sentence)
    published = publication_days(sentence, tonight) + editions(sentence, tonight)

    def within(at, spans):
        return any(start <= at < end for start, end in spans)
    problems += [problem for span, stated in dates if not within(span[0], published)
                 and (problem := date_problem(stated, support, tonight))]
    months_years = [(span, stated) for span, stated in dated_months(sentence)
                    if not any(start <= span[0] < end for (start, end), _ in dates)]
    problems += [problem for span, stated in months_years if not within(span[0], published)
                 and (problem := month_year_problem(stated, support))]
    problems += relative_problems(sentence, support, tonight)
    problems += rank_problems(sentence, support)
    dates += months_years
    codes = [match for match in _CODE.finditer(sentence) if not ISO_DATE.fullmatch(match.group())]
    publishers, unnamed = named_publishers(sentence, support, tonight)  # whole names: "Bank of England" is not England
    problems += unnamed
    lowered = support.lower()
    problems += [f"the term {match.group()} is not in the claims or figures it names" for match in codes
                 if not contains(lowered, match.group().lower())]
    skip = [span for span, _ in dates] + [match.span() for match in codes]
    problems += [f"the amount {found.group()} has two scales, a slip even if a claim makes it: leave that amount out"
                 for found in _DOUBLED_SCALE.finditer(sentence)]
    amiss, matched = amount_problems(sentence, support, skip)
    problems += amiss
    undated_support = undated(support)
    held_numbers = {value(found.group()) for found in _NUMBER.finditer(undated_support)}
    for found in _NUMBER.finditer(sentence):
        number = found.group()
        if any(start <= found.start() < end for start, end in skip):
            continue
        if value(number) not in held_numbers and not any(
                each["number"] == number for each in amounts(sentence, skip) if each["unit"]):
            problems.append(f"the number {number} is not in the claims or figures it names")
    for word in dict.fromkeys(found.group().lower() for found in _WORD_NUMBER.finditer(sentence)
                              if not within(found.start(), publishers)):  # "Net Zero"
        if not contains(word_form(lowered), word_form(word)):
            problems.append(f"the number word {word} is not in the claims or figures it names")
    # A unit of an amount already matched may be one the support does not name (759 GW for its 759,180 MW).
    rest = "".join(" " if any(start <= n < end for start, end in matched) else c for n, c in enumerate(sentence))
    measured = _PERCENT.sub("%", cubic_feet_in_words(rest)).lower()
    held = _PERCENT.sub("%", cubic_feet_in_words(support)).lower()
    for unit, pattern in UNITS.items():
        if re.search(pattern, measured) and not re.search(pattern, held) and not (
                unit in SMALLER and re.search(UNITS[SMALLER[unit]], held)):
            problems.append(f"the unit {unit} is not in the claims or figures it names")
    months = {month_of(found.group()) for found in MONTH.finditer(sentence)
              if not within(found.start(), published)}
    for month in sorted(months, key=MONTHS.index):
        if not has_month(month, support):
            problems.append(f"the date {month} is not in the claims or figures it names")
    for found in _NAME.finditer(sentence):
        word = found.group().removesuffix("'s")
        if MONTH.fullmatch(word) or word.lower() in OPENERS and opens(sentence, found.start()):
            continue
        if within(found.start(), [*(match.span() for match in codes), *matched, *publishers, *published]):
            continue
        if not contains(lowered, word.lower()) and not contains(held, cubic_feet_in_words(word).lower()) \
                and not implied(word, support):
            kind = "day" if word in WEEKDAYS else "name"
            problems.append(f"the {kind} {word} is not in the claims or figures it names")
    return list(dict.fromkeys(problems))


# The model check


def tonight_for(rests_on, given, day):
    """What a sentence's dates and publishers are read against: the night's day, when and by whom its sources were
    published, whether any of it is new, and whose each claim is."""
    of_each = [[source_of(each) for each in given[id_].get("sources", ())] for id_ in rests_on]
    names = [frozenset(name for source in sources for name in (source.publisher, source.publication) if name)
             for sources in of_each]
    return Tonight(date.fromisoformat(day), tuple(dict.fromkeys(chain.from_iterable(of_each))),
                   any(given[each]["new"] for each in rests_on),
                   tuple((name, support_text([each], given)) for name, each in zip(names, rests_on)))


def source_of(given):
    """A claim's source, as the writer was given it, for the code check. One with no publication date states when it was
    saved ("retrieved 2026-12-13"), which dates nothing in it."""
    def day(stated):
        return date.fromisoformat(stated) if stated and re.fullmatch(r"\d{4}-\d{2}-\d{2}", stated) else None
    publisher, publication = (plain(given[key]) if given.get(key) else None for key in ("publisher", "publication"))
    return Source(day(given.get("date")), publisher, publication, day(given.get("meeting_ended")))


def checker_input(sentences, given, day):
    """What the check call is sent: the item's numbered sentences and the claims and figures they name."""
    named = list(dict.fromkeys(each for sentence in sentences for each in sentence["rests_on"]))
    return {"tonight": day,
            "sentences": [{"number": n, "text": s["text"], "rests_on": s["rests_on"]} for n, s in enumerate(sentences, 1)],
            "claims": [given[each] for each in named if is_claim(given[each])],
            "figures": [given[each] for each in named if not is_claim(given[each])]}


def answered_verdicts(raw):
    """The list of verdicts in a raw check answer; anything else raises ValueError."""
    return answered_list(raw, "sentences", "check")


def verdicts_of(raw, count):
    """One verdict per sentence, by number; ValueError when the answer cannot be read or a sentence has no readable
    verdict, since an item is never judged on a verdict that was not given. A sentence given more than one verdict is
    supported only if every one says so."""
    answer = answered_verdicts(raw)
    by_number = {}
    for each in answer:  # only a whole number names a sentence (True, "1" or [1] does not)
        if isinstance(each, dict) and type(each.get("number")) is int:
            by_number.setdefault(each["number"], []).append(each)
    verdicts = []
    for number in range(1, count + 1):
        given = by_number.get(number, [])
        said = {each.get("verdict") for each in given}
        if not given or not said <= {SUPPORTED, NOT_SUPPORTED}:
            raise ValueError(f"no readable verdict for sentence {number}")
        if NOT_SUPPORTED in said:  # one "not supported" stands, whatever else the answer says of the sentence
            verdicts.append({"verdict": NOT_SUPPORTED, "reason": "; ".join(
                str(each.get("reason") or "") for each in given if each.get("verdict") == NOT_SUPPORTED)})
        else:
            verdicts.append({"verdict": SUPPORTED, "reason": str(given[0].get("reason") or "")})
    return verdicts


# One version of an item


def checked_version(label, sentences, given, day, sources, check_call, versions):
    """One version of an item, checked and added to `versions`: each sentence with the claims and figures it names,
    its code problems and its verdict, and whether the version passed. The model is asked only when every sentence
    passed code. The version is on record before the call, so one the money stops still shows its sentences."""
    shown = [{"text": s["text"], "rests_on": s["rests_on"],
              "claims": {each: given[each]["statement"] for each in s["rests_on"] if is_claim(given[each])},
              "figures": {each: given[each]["text"] for each in s["rests_on"] if not is_claim(given[each])},
              "code": code_problems(s["text"], support_text(s["rests_on"], given, sources),
                                    tonight_for(s["rests_on"], given, day))
              + outlets.problems(s["text"], s["rests_on"], given)} for s in sentences]
    version = {"version": label, "sentences": shown, "passed": False}
    versions.append(version)
    if any(s["code"] for s in shown):
        version.update(model_check={"skipped": "a sentence failed the code check"}, passed=False,
                       reasons=[f"sentence {n}: {problem}" for n, s in enumerate(shown, 1) for problem in s["code"]])
        return version
    payload = for_model(checker_input(sentences, given, day))
    if payload is None:
        version.update(model_check={"skipped": SCREENED_OUT}, passed=False,
                       reasons=["the item's text was held back by the screening, so it cannot be checked"])
        return version
    # An answer without a verdict for every sentence is not kept for a night run again (money.paid_call).
    raw = check_call(CHECK_INSTRUCTIONS, model_input(payload), usable=lambda answer: verdicts_of(answer, len(shown)))
    version["model_check"] = {"received": payload, "raw_answer": raw}
    try:
        verdicts = verdicts_of(raw, len(shown))
    except ValueError as error:  # not a verdict on what the item says: the item is left unchecked (check_item)
        version.update(unreadable=f"the check's answer could not be read ({error})")
        return version
    for sentence, verdict in zip(shown, verdicts):
        sentence["verdict"] = verdict
    version.update(passed=all(s["verdict"]["verdict"] == SUPPORTED for s in shown),
                   reasons=[f"sentence {n}: not supported: {s['verdict']['reason']}" for n, s in enumerate(shown, 1)
                            if s["verdict"]["verdict"] != SUPPORTED])
    return version


def answered_repair(raw):
    """The list of sentences in a raw repair answer; anything else raises ValueError."""
    return answered_list(raw, "sentences", "repair")


def repaired(sentences, given, day, reasons, repair_call):
    """(the repaired sentences, the repair's record). The repair sees the item, the claims and figures it was written
    from and the reasons it failed; its sentences are held to the same rules as the writer's (writing.py)."""
    payload = for_model({"tonight": day,
                         "sentences": [{"number": n, "text": s["text"], "rests_on": s["rests_on"]}
                                       for n, s in enumerate(sentences, 1)],
                         "claims": [entry for entry in given.values() if is_claim(entry)],
                         "figures": [entry for entry in given.values() if not is_claim(entry)],
                         "failed_because": reasons})
    if payload is None:
        return [], {"skipped": SCREENED_OUT}
    raw = repair_call(REPAIR_INSTRUCTIONS, model_input(payload))
    record = {"received": payload, "raw_answer": raw, "rejected": []}
    try:
        answer = answered_repair(raw)
    except ValueError as error:  # check_item leaves the item unchecked
        return [], {**record, "unreadable": f"the repair's answer could not be read ({error})"}
    kept = []
    for sentence in answer:
        read, reason = read_sentence(sentence, given)
        if reason:
            record["rejected"].append({"answer": sentence, "reason": reason})
        else:
            kept.append(read)
    return kept, record


def passing(version, versions):
    """The sentences of a failed version that nothing is held against: no code problem, and no refusal by the model in
    any of the item's `versions`. One the model never saw counts as passing, since what is left is checked again; none
    of a version the screening held back does."""
    if version["model_check"].get("skipped") == SCREENED_OUT:
        return []
    refused = [(s["text"], s["rests_on"]) for each in versions for s in each["sentences"]
               if s.get("verdict", {}).get("verdict") == NOT_SUPPORTED]
    return [{"text": s["text"], "rests_on": s["rests_on"]} for s in version["sentences"]
            if not s["code"] and (s["text"], s["rests_on"]) not in refused]


def unchecked(record, cause, detail):
    """An item's record dropped because it could not be checked, for `cause` (MONEY, UNREADABLE or FAILED_CALL)."""
    return {**record, "outcome": "dropped", "unchecked": {"cause": cause, "detail": detail},
            "reason": f"unchecked: {detail}"}


def check_item(item, given, day, sources, check_call, repair_call):
    """One item's checking record: every version of it, the repair, and whether it is kept (as written, "repaired" or
    "shortened", with its final sentences) or dropped (with the reason, and with `unchecked` when it was lost without
    a check)."""
    record = {"pick": item["pick"], "versions": [], "repair": None}
    if check_call is None or repair_call is None:
        return {**record, "outcome": "dropped", "reason": "unchecked: no checking model is switched on"}
    try:
        first = checked_version("written", item["sentences"], given, day, sources, check_call, record["versions"])
        if "unreadable" in first:
            return unchecked(record, UNREADABLE, first["unreadable"])
        if first["passed"]:
            return {**record, "outcome": "kept", "sentences": item["sentences"]}
        sentences, record["repair"] = repaired(item["sentences"], given, day, first["reasons"], repair_call)
        if "unreadable" in record["repair"]:
            return unchecked(record, UNREADABLE, record["repair"]["unreadable"])
        failed = [first]  # the versions to take the passing sentences of, in this order
        if not sentences:
            why = "failed its check, and the repair left no sentence: " + "; ".join(first["reasons"])
        elif not tells_news(sentences, given):  # the repair took the news out and left its background (writing.py)
            why = "failed its check, and the repair left nothing new tonight: " + "; ".join(first["reasons"])
        else:
            second = checked_version("repaired", sentences, given, day, sources, check_call, record["versions"])
            if "unreadable" in second:
                return unchecked(record, UNREADABLE, second["unreadable"])
            if second["passed"]:
                return {**record, "outcome": "repaired", "sentences": sentences}
            why = "failed its check again after one repair: " + "; ".join(second["reasons"])
            failed = [second, first]
        for version in failed:  # each round leaves out a sentence more, so this ends
            while (left := passing(version, record["versions"])) and tells_news(left, given):
                version = checked_version("shortened", left, given, day, sources, check_call, record["versions"])
                if "unreadable" in version:
                    return unchecked(record, UNREADABLE, version["unreadable"])
                if version["passed"]:
                    return {**record, "outcome": "shortened", "sentences": left}
        if (last := record["versions"][-1])["version"] == "shortened":
            why += "; what was left of it failed too: " + "; ".join(last["reasons"])
        return {**record, "outcome": "dropped", "reason": why}
    except CapReached as error:  # a check or repair that no longer fits leaves the item unchecked, and so dropped
        return unchecked(record, MONEY, str(error))
    except UnreadableAnswer as error:  # cut off at its output limit (models.py): the model's doing, no failed call
        return unchecked(record, UNREADABLE, f"a check's or repair's answer could not be read ({error})")
    except Exception as error:  # a provider's error loses this item only, not the items checked before it
        if refused := cap_reached_inside(error):  # the cap's refusal, wrapped by the provider's client: no outage
            return unchecked(record, MONEY, str(refused))
        return unchecked(record, FAILED_CALL, f"a check or repair call failed: {type(error).__name__}: {error}")


def check(items, received, check_call, repair_call, model, *, sources):
    """The checking record of the night: each written item checked, repaired once, then shortened or dropped.
    `received` is what the writer was given (writing.writer_input), so code and the model check against exactly what
    it saw; `sources` is each figure's source id by its list id, so a sentence may name the figure's publisher."""
    given = {d["pick"]: {entry["id"]: entry for entry in d["claims"] + d["figures"]} for d in received["developments"]}
    checked = [check_item(item, given[item["pick"]], received["tonight"], sources, check_call, repair_call) for item in items]
    return {"checker": {"model": model, "same_model_as_writer": True, "note": same_model_note(model)},
            "prompts": PROMPT_VERSIONS, "items": checked,
            "kept": [{"pick": each["pick"], "sentences": each["sentences"]} for each in checked if "sentences" in each],
            "dropped": [{"pick": each["pick"], "reason": each["reason"], "sentences": last_sentences(each, item)}
                        for each, item in zip(checked, items) if each["outcome"] == "dropped"],
            # Items lost without a check, not for what they say: the night reports each (night.py).
            "unchecked": [{"pick": each["pick"], **each["unchecked"]} for each in checked if "unchecked" in each]}


def last_sentences(checked, item):
    """The texts of a dropped item's last version, or of the item as written when none was checked."""
    sentences = checked["versions"][-1]["sentences"] if checked["versions"] else item["sentences"]
    return [sentence["text"] for sentence in sentences]
