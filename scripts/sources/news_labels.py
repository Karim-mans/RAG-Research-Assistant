"""Topics and region of a news item, from plain word rules and no model.

An item has any of four topics, or none (then it is listed on Home only), and one region:

1. Topics come from the title. Only when it names none are they taken from the opening words: a title says what an item is
   about, while an opening paragraph also mentions things in passing.
2. The region is that of the place the title names first: the US, the UK, or "global" for any other country, several, or
   the world. So "U.S. coal exports to China fell" is US and "China, the United States and Japan hold most stocks" is
   global. Between the US and the UK the publisher's own country wins. The opening words are read the same way when the
   title names no place; with none there either, the region is the publisher's own country.

Coal, hydrogen, nuclear fusion, electric and hybrid cars, and "clean energy" in general are no topic. Nuclear power and
coal-fired power are electricity. An item about wind, sun, water or another renewable source is renewables, and also
electricity only when it names electricity in its own right: nuclear power, coal-, gas- or oil-fired power, the grid or
transmission lines. So "Solar generation passed coal" is renewables, and "Nuclear and hydropower output rose" both.
Great British Energy, the UK's publicly owned clean power company, is renewables, but its nuclear arm (Great British
Energy – Nuclear) is electricity.

The rules are frozen at v1 since 2026-12-22. They may change only to correct a materially misleading label, such as a US
story labelled UK.
"""

import re

# Whether the news file carries the labels, and so whether the pages show them and pick a topic's own items. On since
# Karim accepted v1 (2026-12-22), although both checks by hand failed as measured (docs/evaluation.md, "Results of the
# label checks").
SHOW_LABELS = True

TOPICS = ("oil", "gas", "electricity", "renewables")
REGIONS = ("us", "uk", "global")

# Every publisher in the news list needs its country here.
HOME = {"eia_news": "us", "eia_steo": "us", "eia_gas_storage": "us", "eia_petroleum": "us", "bls": "us", "fed": "us",
        "ons": "uk", "ofgem": "uk", "desnz": "uk", "commons_library": "uk"}

# The publishers whose opening words say what an item is about: EIA's articles and weekly reports start with the news,
# and GOV.UK gives each announcement a summary line. The others are read by title alone. The statistics offices and
# central banks open with housekeeping or name energy only as one price among many, and the price cap and outlook files
# open with a cover page. EIA's articles also have summaries written by a model: they are not used, because the labels
# would then rest on a model's choice of words and not on the publisher's.
OPENS_WITH_THE_NEWS = frozenset({"eia_news", "eia_gas_storage", "eia_petroleum", "desnz"})
OPENING_LENGTH = 500  # characters, so that a person checking the rules can be shown all they read
NOTE_ABOUT_THE_ARTICLE = re.compile(r"(the|this)?\s*(TIE|article)\b.*\b(updated|corrected|reposted)\b", re.I)

# Every edition of the outlook has a chapter on each topic, which its title does not say.
COVERS = {"eia_steo": TOPICS}

# Electric and hybrid cars and their batteries, which are sold to drivers and are no news about electricity. One form a
# line, the longer before the shorter that starts the same way.
CAR_FORMS = [
    r"(EVs?|electric[- ](vehicles?|cars?)) batter(y|ies)",
    r"(hybrid|battery|plug-in)( hybrid)?[- ]electric( vehicles?| cars?| sales)?",  # "plug-in hybrid electric vehicles"
    r"(electric|hybrid|plug-in)( and plug-in| or hybrid)?( hybrid)?[- ](vehicles?|cars?|vans?|trucks?|bus(es)?|SUVs?)",
    r"hybrid( vehicle| car)? sales|hybrids|EVs?",
]
CARS = "|".join(CAR_FORMS)
# Names that hold another topic's word, and the word each one is read as. Fusion makes no power yet, so it is no news
# about electricity either. Great British Energy is the UK's clean power company, but its nuclear arm is electricity.
READ_AS = [(re.compile(rf"\b({names})\b", re.I), word) for names, word in (
    (r"greenhouse gas(es)?|nuclear decommissioning authority|national grid|heat batter(y|ies)|wind[- ]?down", ""),
    (rf"(nuclear )?fusion( energy| power| reactors?| plants?)?|{CARS}", ""),
    (r"Great British Energy\W+Nuclear", "nuclear"),
    (r"Great British Energy|GB Energy", "renewables"),
    (r"biodiesel|renewable diesel|ethanol|sustainable aviation fuel|biomass", "biofuel"),
    (r"(natural|hydrocarbon) gas( plant)? liquids|liquefied petroleum gas(es)?", "petroleum"))]
WORDS = {
    "oil": r"oil|crude|petroleum|gasoline|petrol|diesel|distillate|jet fuel|bunker fuel|transportation fuels?|kerosene"
           r"|propane|butane|ethane|refiner(y|ies)|refining|OPEC\+?|Brent|WTI|at the pump",
    "gas": r"gas|LNG|Henry Hub|price cap|cap rates",
    "electricity": r"electric|electrical|electricity|electrify"
                   r"|power (plants?|stations?|grid|sector|generat\w+|prices?|demand|consumption|supply|markets?|cable)"
                   r"|(coal|gas)-fired|nuclear|reactors?|grid|transmission lines?|pylons?|batter(y|ies)|price cap|cap rates"
                   r"|(coal|gas|fossil|oil|petroleum)[- ]generat(ion|ing|ed|es?)|generating (capacity|units?|plants?)",
    "renewables": r"renewables?|solar|wind|hydro|hydropower|hydroelectric(ity)?|geothermal|tidal|biofuels?",
}

# Places, as capitalised names: "us" is a word and "US" a country.
PLACES = {
    "us": r"U\.?S\.?(?!\w)|United States\b|America\b(?<!Latin America)(?<!South America)|Lower 48\b|Alaskan?\b|California\b"
          r"|Texas\b|New England\b|New York\b|Gulf Coast\b|Permian\b",
    "uk": r"UK\b|United Kingdom\b|(Great )?Britain\b|British\b(?![- ](?i:thermal))|(?<!New )England\b|Scotland\b|Scottish\b|(?<!South )Wales\b|Welsh\b"
          r"|Northern Ireland\b|North Sea\b",
    "global": r"[Gg]lobal(ly)?\b|[Ww]orld(wide)?\b|[Ii]nternational\b|[Cc]ountries\b|OPEC\b|COP\d+\b|Europe(an)?\b"
              r"|Asian?\b|Africa\b|Middle East\b|Latin America\b|South America\b|Caribbean\b|Strait of Hormuz\b|Red Sea\b"
              r"|Russian?\b|Ukraine\b|Chin(a|ese)\b|India\b|Japan\b|South Korea\b|Canad(a|ian)\b|(?<!New )Mexic(o|an)\b"
              r"|Brazil\b|Argentina\b|Guyana\b|Venezuelan?\b|Colombian?\b|Norw(ay|egian)\b"
              r"|Germany?\b|France\b|Spain\b|Italy\b|Netherlands\b|Türkiye\b|Turkey\b|Iran\b|Iraq\b|Saudi Arabia\b|Qatar\b"
              r"|UAE\b|United Arab Emirates\b|Kuwait\b|Israel\b|Egypt\b|Nigeria\b|Angola\b|Australia\b|Indonesia\b|Singapore\b"
              r"|EU\b|Poland\b|Greece\b|Portugal\b|Sweden\b|Denmark\b|Finland\b|Belgium\b|(?<!Northern )Ireland\b"
              r"|Switzerland\b|Austria\b|Hungary\b|Romania\b|Bulgaria\b|Kazakhstan\b|Azerbaijan\b|Pakistan\b|Bangladesh\b"
              r"|Vietnam\b|Thailand\b|Malaysia\b|Philippines\b|Taiwan\b|New Zealand\b|Oman\b|Yemen\b|Syria\b|Bahrain\b"
              r"|Libya\b|Algeria\b|Morocco\b|Mozambique\b|Ghana\b|Kenya\b|Chile\b|Peru\b|Ecuador\b|Bolivia\b|Trinidad\b",
}
# Praise, money from abroad for something at home, or an agency named after the world that an item quotes whatever it is
# about: none says anything of other places.
NO_PLACE = re.compile(r"\bworld(['’]s (first|\w+est|leading)|[- ](leading|class|first))\b|\binternational invest(ors?|ment)\b"
                      r"|\binternational (atomic )?energy agency\b|\bworld nuclear association\b|\bworld bank\b", re.I)

# Electricity named in its own right, which keeps the topic beside renewables: "Nuclear and hydropower output rose" is
# both, "Solar generation with battery storage rises" renewables only. Fusion is read away before this is searched.
ELECTRICITY_OF_ITS_OWN = re.compile(r"\b(nuclear|reactors?|(coal|gas|oil|petroleum|fossil)[- ](fired|generated|generation)"
                                    r"|grid|transmission lines?)\b", re.I)
IS_ABOUT = {topic: re.compile(rf"\b({words})\b", re.I) for topic, words in WORDS.items()}
NAMES = {region: re.compile(rf"\b({places})") for region, places in PLACES.items()}


def opening_words(doc):
    """The opening of a saved document that the rules read beside its title; empty for a publisher read by title."""
    if doc["source"] not in OPENS_WITH_THE_NEWS:
        return ""
    openings = (" ".join(text.split()) for text in doc.get("paragraphs") or [])
    text = next((text for text in openings if text and not NOTE_ABOUT_THE_ARTICLE.match(text)), "")
    return text if len(text) <= OPENING_LENGTH else text[:OPENING_LENGTH - 2].rsplit(" ", 1)[0] + " …"


def labels(source, title, text):
    """{"topics": [...], "region": ...} of an item, from its title and its opening words."""
    return {"topics": list(COVERS.get(source) or topics_in(title) or topics_in(text)),
            "region": region_in(title, HOME[source]) or region_in(text, HOME[source]) or HOME[source]}


def topics_in(text):
    for names, word in READ_AS:
        text = names.sub(word, text)
    found = [topic for topic in TOPICS if IS_ABOUT[topic].search(text)]
    # The renewables page holds what renewable sources make, their electricity included, so the electricity page need
    # not hold it twice. Only another source of power, or the grid, makes an item about electricity as well.
    if "renewables" in found and not ELECTRICITY_OF_ITS_OWN.search(text):
        return [topic for topic in found if topic != "electricity"]
    return found


def region_in(text, home):
    """The region of the first place the text names, or None. `home` wins over the other of the US and the UK, whichever
    is named first: "US and UK sign a pact" is UK news from a UK department."""
    text = NO_PLACE.sub("", text)
    found = {region: match.start() for region in REGIONS if (match := NAMES[region].search(text))}
    first = min(found, key=found.get, default=None)
    return home if home in found and first != "global" else first
