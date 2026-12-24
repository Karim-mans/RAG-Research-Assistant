"""Whether a news item is about inflation or interest rates, from plain word rules and no model.

The rules follow those that give news items their energy topics (news_labels.py, on its own branch), so that the two
can become one module: topics come from the title, and only when the title names no subject at all from the opening
words, and only for publishers whose opening is the news. A title says what an item is about, while an opening also
mentions things in passing: an EIA article on solar costs may note higher interest rates in its first sentence, a Fed
statement weighs inflation in every one, and an Ofgem announcement explains a price cap with inflation. Those items are
not about these topics. A statistics bulletin or a central bank statement that is about them says so in its title.
"""

import re

# Whether the news file carries these topics, and so whether the Economy pages pick their own items. Off until the rules
# have been checked by hand on real items; until then both pages show the shared list.
SHOW_ECONOMY_TOPICS = False

TOPICS = ("inflation", "interest_rates")

# As in news_labels.py: EIA's articles and weekly reports start with the news, and GOV.UK gives each announcement a
# summary line. Statistics offices and central banks open with housekeeping, and the outlook with a cover page.
OPENS_WITH_THE_NEWS = frozenset({"eia_news", "eia_gas_storage", "eia_petroleum", "desnz"})
OPENING_LENGTH = 500  # characters, so that a person checking the rules can be shown all they read
NOTE_ABOUT_THE_ARTICLE = re.compile(r"(the|this)?\s*(TIE|article)\b.*\b(updated|corrected|reposted)\b", re.I)

WORDS = {
    "inflation": r"(dis|de)?inflation(ary)?|consumer prices?|consumer price ind(ex|ices)|producer price ind(ex|ices)|CPIH?"
                 r"|RPI|PCE price|price index|cost[- ]of[- ]living",
    "interest_rates": r"interest rates?|Bank Rate|base rate|policy rates?|federal funds|fed funds|FOMC"
                      r"|Federal Open Market Committee|Monetary Policy Committee|monetary policy|borrowing costs?"
                      r"|mortgage rates?|SONIA|gilt yields?|Treasury yields?"
                      r"|rate (cut|rise|hike|increase|decision)s?",
}
# Until these rules join news_labels.py, whose energy topics also count as a title naming a subject, these words stand
# in for them: a title that names one of them is about that, and its opening is not read.
ENERGY = r"energy|oil|crude|petroleum|gasoline|petrol|diesel|distillates?|jet fuel|propane|refiner(y|ies)|natural gas" \
         r"|gas|LNG|electric\w*|power|grid|coal|nuclear|solar|wind|hydro\w*|renewables?|biofuels?|batter(y|ies)|price cap"

IS_ABOUT = {topic: re.compile(rf"\b({words})\b", re.I) for topic, words in WORDS.items()}
NAMES_ENERGY = re.compile(rf"\b({ENERGY})\b", re.I)


def opening_words(doc):
    """The opening of a saved document that the rules read beside its title; empty for a publisher read by title."""
    if doc["source"] not in OPENS_WITH_THE_NEWS:
        return ""
    openings = (" ".join(text.split()) for text in doc.get("paragraphs") or [])
    text = next((text for text in openings if text and not NOTE_ABOUT_THE_ARTICLE.match(text)), "")
    return text if len(text) <= OPENING_LENGTH else text[:OPENING_LENGTH - 2].rsplit(" ", 1)[0] + " …"


def topics(title, opening):
    """The item's topics among TOPICS: the title's, or, when the title names no subject at all, the opening's."""
    named = topics_in(title)
    if named or NAMES_ENERGY.search(title):
        return named
    return topics_in(opening)


def topics_in(text):
    return [topic for topic in TOPICS if IS_ABOUT[topic].search(text)]
