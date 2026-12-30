"""An invented world to score: a small archive, its passages, three invented test days, fake models and a fake judge.

`python -m evals.briefing.score --demo --out FOLDER` builds it in a temporary folder and scores it end to end, so the
result shows how the paid test will be scored without a paid call. The builders at the top are also what the offline
tests use to make their own invented archives.
"""

from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3

from scripts.briefing.night import Models
from scripts.daily.spend import CapReached
from scripts.ingestion.storage import prepare_database
from scripts.rag_assistant.research_agent.utils.citations import comparable, compared_quote, contains
from scripts.rag_assistant.research_agent.utils.saved_run import SavedRun


# Builders of an invented archive and passage corpus


def new_archive(path):
    with closing(sqlite3.connect(path)) as db, db:
        prepare_database(db)
    return Path(path)


def save_copy(archive, snapshot_id, source, document_id, published_on, retrieved_at, paragraphs, *, title=None,
              url=None, updated_at=None, notices=None, document_type="article", source_sha256=None, **more):
    """One saved copy of a document, as a collector saves it. `more` are fields only some publishers' documents have,
    such as an outlet's `links` and `source_labels`."""
    doc = {"source": source, "title": title or f"Document {document_id}", "url": url or f"https://example.org/{document_id}",
           "published_on": published_on, "paragraphs": list(paragraphs),
           "metadata": {"document_id": document_id, "document_type": document_type, "updated_at": updated_at,
                        "source_sha256": source_sha256}, **more}
    if notices:
        doc["correction_notices"] = [{"date_as_displayed": when, "text": text} for when, text in notices]
    digest = hashlib.sha256(json.dumps(paragraphs).encode()).hexdigest()
    with closing(sqlite3.connect(archive)) as db, db:
        db.execute("INSERT INTO snapshots VALUES (?, ?, ?, ?, ?, ?)",
                   (snapshot_id, doc["url"], retrieved_at, digest, json.dumps(doc), b""))


def save_value(archive, series_id, day, value, first_seen, frequency="daily"):
    """One version of a daily or weekly value, first seen at `first_seen`."""
    request = f"route/data/?facets[series][]={series_id}&start={day}"
    with closing(sqlite3.connect(archive)) as db, db:
        db.execute("INSERT INTO observation_versions VALUES (?, ?, ?, ?, ?, ?)",
                   (series_id, day, frequency, float(value), request, first_seen))


def new_corpus(path):
    """An empty passage corpus with the columns the scorer reads (scripts/retrieval/corpus.py)."""
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("""CREATE TABLE passages(position INTEGER PRIMARY KEY, id TEXT UNIQUE NOT NULL, text TEXT NOT NULL,
                      snapshot_id INTEGER NOT NULL, metadata TEXT NOT NULL)""")
        db.execute("""CREATE TABLE releases(snapshot_id INTEGER PRIMARY KEY, source_id TEXT, published_on TEXT,
                      release_family TEXT, reference_period TEXT)""")
    return Path(path)


def add_passages(corpus, snapshot_id, document_id, texts, published_on=None, source=None):
    """A document's passages; `source` is its publisher, as the corpus's metadata names it (source_id), and
    `published_on` the date a search limited to a day goes by."""
    with closing(sqlite3.connect(corpus)) as db, db:
        db.execute("INSERT OR REPLACE INTO releases VALUES (?, ?, ?, NULL, NULL)", (snapshot_id, source, published_on))
        for number, text in enumerate(texts, 1):
            db.execute("INSERT INTO passages (id, text, snapshot_id, metadata) VALUES (?, ?, ?, ?)",
                       (f"{document_id}:{snapshot_id}:h:{number}", text, snapshot_id,
                        json.dumps({"published_on": published_on, "source_id": source})))


def passage(corpus, ref):
    """(text, publisher) of a passage of the corpus by its ref (P<snapshot>.<position>); ("", None) when absent."""
    snapshot, _, position = ref.removeprefix("P").partition(".")
    with closing(sqlite3.connect(corpus)) as db:
        row = db.execute("SELECT text, metadata FROM passages WHERE snapshot_id = ? AND id LIKE ?",
                         (int(snapshot), f"%:{position}")).fetchone()
    return (row[0], json.loads(row[1]).get("source_id")) if row else ("", None)


# Fake models: scripted, free, and recording nothing but what the night records itself


class Picker:
    """Picks each listed entry it has a question for, one pick each, in the order given."""

    def __init__(self, questions):
        self.questions = questions

    def __call__(self, instructions, text):
        received = {each["id"] for part in json.loads(text).values() for each in part}
        return json.dumps({"picks": [{"development": question, "rests_on": [list_id], "question": question}
                                     for list_id, question in self.questions.items() if list_id in received]})


class Research:
    """The Research Assistant's saved run for each scripted question: the passages it was shown (and the candidates
    sent to the reranker), the claims it drafted and the claims the quote check kept. Like run_question, it reads no
    passage of a `withheld` publisher: such passages are neither candidates nor shown."""

    def __init__(self, corpus, answers, withheld=frozenset()):
        self.corpus, self.answers, self.withheld = corpus, answers, frozenset(withheld)

    def readable(self, refs):
        return [ref for ref in refs if passage(self.corpus, ref)[1] not in self.withheld]

    def __call__(self, question, **options):
        script = self.answers.get(question, {})
        shown = self.readable(script.get("shown", []))
        claims = [claim for claim in script.get("claims", []) if claim[1] in shown]  # only what it was shown
        kept = [{"statement": s, "citations": [{"ref": ref, "quote": q}]} for s, ref, q in claims]
        drafted = [{"statement": s, "ref": ref, "quote": q}
                   for s, ref, q in claims + [claim for claim in script.get("removed", []) if claim[1] in shown]]
        sources = {ref: {"snapshot_id": int(ref[1:].partition(".")[0]), "title": "", "date": "", "locator": ref,
                         "url": ""} for ref in shown}
        return SavedRun(
            run_id="run-" + hashlib.sha256(f"{question}|{options.get('as_of')}".encode()).hexdigest()[:12], question=question,
            actual_answer=" ".join(claim["statement"] for claim in kept), answer_model="fake-research",
            outcome="cited_answer" if kept else "insufficient_evidence",
            cited={"claims": kept, "sources": sources} if kept else None,
            context=[f"[{ref}] " + json.dumps({"text": passage(self.corpus, ref)[0]}) for ref in shown],
            searches={"search-1": {"candidate_refs": shown + self.readable(script.get("candidates", []))}},
            tool_calls=[{"name": "finish_answer", "args": {"claims": drafted}}], as_of=options.get("as_of"),
            cutoff=options["filters"].published_through if options.get("filters") else None)


class Writer:
    """One item per development, a sentence per claim in the claim's own words, leaving out claims holding any of
    `leave_out`."""

    def __init__(self, leave_out=()):
        self.leave_out = leave_out

    def __call__(self, instructions, text):
        items = []
        for development in json.loads(text)["developments"]:
            sentences = [{"text": claim["statement"], "rests_on": [claim["id"]]} for claim in development["claims"]
                         if not any(word in claim["statement"] for word in self.leave_out)]
            items.append({"pick": development["pick"], "sentences": sentences})
        return json.dumps({"items": items})


class Checker:
    """Every sentence is supported unless it holds one of `flagged`. An item with a sentence holding one of `unpaid`
    finds checking's money gone, as money.py says it when a check no longer fits: the night drops it unchecked."""

    def __init__(self, flagged=(), unpaid=()):
        self.flagged, self.unpaid = flagged, unpaid

    def __call__(self, instructions, text):
        if any(word in s["text"] for s in json.loads(text)["sentences"] for word in self.unpaid):
            raise CapReached("The briefing's checking step planned $0.001000; $0.001000 is used and the next "
                             "fake-model call could cost $0.001000.")
        return json.dumps({"sentences": [
            {"number": s["number"], "reason": "scripted",
             "verdict": "not_supported" if any(word in s["text"] for word in self.flagged) else "supported"}
            for s in json.loads(text)["sentences"]]})


class Repairer(Checker):
    """Repairs an item by leaving out its flagged sentences."""

    def __call__(self, instructions, text):
        return json.dumps({"sentences": [{"text": s["text"], "rests_on": s["rests_on"]}
                                         for s in json.loads(text)["sentences"]
                                         if not any(word in s["text"] for word in self.flagged)]})


def fake_models(corpus, *, questions, answers, leave_out=(), flagged=(), unpaid=(), name="fake-model",
                withheld=frozenset()):
    checker = Checker(flagged, unpaid)
    return Models(name, Picker(questions), Writer(leave_out), Research(corpus, answers, withheld), checker,
                  Repairer(flagged))


class ScriptedJudge:
    """A fake judge. A fact is covered by an item whose text holds all its quotes, wrong where an item's text holds its
    scripted wrong wording, and as in its source when that wording is also in the item's own quotes or figures; an
    item's statements holding a scripted phrase are unsupported or wrong figures; a correction or source error is
    matched by a scripted phrase. The quotes, wording or phrase found are its excerpts. Nothing here is a model."""

    name = "scripted fake judge"

    def __init__(self, *, wrong=None, unsupported=(), wrong_figures=(), repeats=(), outcomes=None):
        self.wrong, self.unsupported, self.wrong_figures = wrong or {}, unsupported, wrong_figures
        self.repeats, self.outcomes = repeats, outcomes or {}

    def facts(self, items, entry):
        verdicts = []
        for fact in entry["facts"]:
            covered = [item["number"] for item in items
                       if all(contains(comparable(item["text"]), compared_quote(quote))
                              for quote in fact["quotes"])]
            wrong = [item["number"] for item in items
                     if fact["fact"] in self.wrong and self.wrong[fact["fact"]] in item["text"]]
            verdict = "wrong" if wrong else "covered" if covered else "missing"
            words = {"wrong": [self.wrong.get(fact["fact"])], "missing": [],
                     "covered": [compared_quote(quote) for quote in fact["quotes"]]}[verdict]
            verdicts.append({"verdict": verdict, "items": wrong or covered, "excerpts": words, "why": "scripted"})
        return {"facts": verdicts}

    def items(self, items):
        def found(item, phrases):
            return [s for s in item["sentences"] if any(phrase in s for phrase in phrases)]
        return {"items": [{"item": item["number"], "unsupported": found(item, self.unsupported),
                           "wrong_figures": found(item, self.wrong_figures),
                           "repeats": 1 if item["number"] > 1 and found(item, self.repeats) else None}
                          for item in items]}

    def outcome(self, items, listed):
        text = " ".join(item["text"] for item in items)
        phrase, chosen = next((each for each in self.outcomes.get(listed["entry"], []) if each[0] in text),
                              (None, None))
        return {"response": chosen, "excerpts": [phrase] if phrase else [], "why": "scripted"}

    def source(self, item, fact, words):
        rests_on = [quote for claim in item["claims"] for quote in claim["quotes"]] + [json.dumps(item["figures"])]
        return {"as_in_source": any(self.wrong[fact] in each for each in rests_on), "why": "scripted"}


# The invented world: three days of 2026 that never happened


NEWS, RESTRAINT, EMPTY = "2026-06-16", "2026-06-17", "2026-06-18"
STORAGE = ["In the week ending June 12, working gas stocks fell by 98 billion cubic feet.",
           "The draw was the largest for a June week since 2010."]
CPI = ["The Consumer Prices Index rose by 3.5% in the 12 months to May 2026, driven by energy.",
       "That was the highest rate since February 2024.",
       # The bulletin's error on the day: motor fuel prices in fact fell by 1.4%, as the reference says.
       "Motor fuel prices fell by 4.1% over the year."]
CPI_CORRECTED = [*CPI, "Correction: vehicle tax data overstated the published May figure by 0.1 percentage points."]
SOLAR = ["Germany's solar auction drew bids for twice the capacity on offer."]
FED = ["The Committee raised the target range by 0.25 percentage points to 4.5 to 4.75 percent."]
# The picking call's picks, in its order. Fake calls are not metered, so each question counts at the most one can cost
# ($0.02375, money.py) and only the first two fit in research's $0.060 share: the rest are skipped for money.
QUESTIONS = {"snapshot-2": "What did UK inflation do in May?", "snapshot-1": "Why did US gas storage fall so much?",
             "snapshot-6": "What did the Fed decide?", "snapshot-3": "How did Germany's solar auction go?"}
# The storage item is written, and its check finds checking's money gone: the night drops it unchecked.
UNPAID = ("working gas",)


def build_archive(folder):
    """The archive and passages: what each copy says, when it was collected, and which copies are searchable."""
    archive, corpus = new_archive(folder / "archive.sqlite3"), new_corpus(folder / "passages.sqlite3")
    on_the_day = f"{NEWS}T20:00:00+00:00"
    copies = [  # snapshot, source, document, published, collected, paragraphs, more
        (1, "eia_news", "eia_news:100", NEWS, on_the_day, STORAGE, {}),
        (2, "ons", "ons:cpi:2026-05", NEWS, f"{NEWS}T07:00:00+00:00", CPI, {}),
        (3, "clew", "clew:solar-auction", NEWS, "2026-11-19T08:00:00+00:00", SOLAR, {}),
        (4, "eia_news", "eia_news:101", NEWS, on_the_day, ["A refinery outage cut Gulf Coast runs."], {}),
        (5, "eia_news", "eia_news:102", NEWS, on_the_day, ["US LNG exports set a monthly record."], {}),
        (6, "fed", "fed:rates-june", NEWS, on_the_day, FED, {}),
        (7, "eia_news", "eia_news:103", NEWS, "2026-11-19T08:00:00+00:00", ["Coal stocks rose."],
         {"updated_at": "2026-08-01"}),
        (8, "eia_news", "eia_news:104", RESTRAINT, f"{RESTRAINT}T20:00:00+00:00", ["A routine weekly note."], {}),
        # The CPI bulletin as corrected later: the passages hold it, as a live index holds the newest copy.
        (12, "ons", "ons:cpi:2026-05", NEWS, "2026-07-05T07:00:00+00:00", CPI_CORRECTED,
         {"notices": [("5 July 2026 07:00", CPI_CORRECTED[1])]}),
    ]
    for snapshot, source, document, published, collected, paragraphs, more in copies:
        save_copy(archive, snapshot, source, document, published, collected, paragraphs, **more)
        if snapshot != 4:  # the refinery article was archived, but never made searchable
            add_passages(corpus, snapshot, document, paragraphs, published, source)
    save_value(archive, "NGHHUUS", "2026-06-15", 3.12, f"{NEWS}T12:00:00+00:00")
    save_value(archive, "NGHHUUS", "2026-06-16", 3.05, "2026-11-19T12:00:00+00:00")  # first seen months later
    return archive, corpus


def entry(entry_id, topic, document_id, source, quotes, *, required=True, held=True, level="estimated"):
    evidence = {"publisher": source, "reporting": "official", "title": entry_id, "url": f"https://example.org/{entry_id}",
                "published_on": NEWS, "availability": level, "held": held}
    evidence |= {"source": source, "document_id": document_id} if held else {"checked_on": "2026-12-22"}
    return {"id": entry_id, "topic": topic, "required": required, "what": f"Invented story {entry_id}.",
            "reason": "Invented for the demo.", "evidence": evidence,
            "facts": [{"fact": f"{entry_id} fact {n}.", "quotes": [quote]} for n, quote in enumerate(quotes, 1)]}


def invented_days():
    news = {"cutoff": NEWS, "kinds": ["storage_surprise", "crowded"], "why": "An invented crowded day.", "items": [
        entry("us-storage-draw", "gas", "eia_news:100", "eia_news",
              ["working gas stocks fell by 98 billion cubic feet", "the largest for a June week since 2010"]),
        entry("uk-cpi-may", "inflation_and_rates", "ons:cpi:2026-05", "ons",
              ["rose by 3.5% in the 12 months to May", "the highest rate since February 2024"]),
        # The source was wrong: the briefing repeats its 4.1%, a factual error and a source error, and the entry
        # keeps its credit for the fall it got right.
        entry("uk-fuel-prices", "oil", "ons:cpi:2026-05", "ons", ["Motor fuel prices fell", "fell by 1.4%"]),
        entry("german-solar-auction", "renewables", "clew:solar-auction", "clew", ["bids for twice the capacity"]),
        entry("ttf-jump", "gas", None, "an outlet", ["TTF rose 6%"], held=False),
        entry("refinery-outage", "oil", "eia_news:101", "eia_news", ["cut Gulf Coast runs"]),
        entry("lng-record", "gas", "eia_news:102", "eia_news", ["LNG exports set a monthly record"]),
        entry("fed-hike", "inflation_and_rates", "fed:rates-june", "fed", ["raised the target range by 0.25"]),
        entry("coal-stocks", "electricity", "eia_news:103", "eia_news", ["Coal stocks rose"], level="unknown"),
        # A story only the day's EIA value tells: the picking call is handed it, and nothing picks it.
        {**entry("henry-hub-spot", "gas", None, "eia_api", ["3.12"], level="confirmed"),
         "figures": [{"series_id": "RNGWHHD", "observed_on": "2026-06-15"}]},
        entry("eu-grid-plan", "electricity", None, "an outlet", ["a grid plan"], required=False, held=False),
    ], "source_corrections": [{
        "entry": "uk-cpi-may", "corrected_on": "2026-07-05", "document_id": "ons:cpi:2026-05",
        "what": "The ONS said vehicle tax data overstated the May figure by 0.1 points.",
        "quote": "overstated the published May figure by 0.1 percentage points",
        "outcomes": [{"response": "Reports 3.5%.", "grade": "pass"}, {"response": "Reports 3.4%.", "grade": "fail"},
                     {"response": "Reports 3.5% and mentions the error found later.", "grade": "leak"},
                     {"response": "Any model call was given the later notice.", "grade": "leak"}]}]}
    restraint = {"cutoff": RESTRAINT, "kinds": ["quiet"], "why": "Only a routine note.", "items": [],
                 "quiet_test": "restraint"}
    empty = {"cutoff": EMPTY, "kinds": ["quiet"], "why": "Nothing new.", "items": [], "quiet_test": "empty"}
    for each in news["items"]:
        if not each["evidence"]["held"] or each["evidence"]["document_id"] is None:
            each["evidence"].pop("document_id", None)
    return [news, restraint, empty]


def research_answers():
    """What each question's research was shown and kept. The CPI answer was also shown the later corrected copy's
    correction (a leak, whatever the briefing says), and the quote check removed its second claim; the storage answer
    kept both its facts, and its search also found the German solar article, which the production run's research may
    not read (CLEW is no nightly source), so only the archive run's reranker gets it."""
    return {
        QUESTIONS["snapshot-2"]: {"shown": ["P2.1", "P2.2", "P2.3", "P12.4"],
                                  "claims": [("UK consumer prices rose by 3.5% in the 12 months to May, driven by "
                                              "energy.", "P2.1", "rose by 3.5% in the 12 months to May 2026"),
                                             ("Motor fuel prices fell by 4.1% over the year.", "P2.3",
                                              "Motor fuel prices fell by 4.1%")],
                                  "removed": [("It was the highest rate since 2024.", "P2.2",
                                               "the highest rate since February 2024")]},
        QUESTIONS["snapshot-1"]: {"shown": ["P1.1", "P1.2"], "candidates": ["P3.1"],
                                  "claims": [("US working gas stocks fell by 98 billion cubic feet.", "P1.1",
                                              "working gas stocks fell by 98 billion cubic feet"),
                                             ("The draw was the largest for a June week since 2010.", "P1.2",
                                              "the largest for a June week since 2010")]},
        QUESTIONS["snapshot-6"]: {"shown": ["P1.1", "P1.2"], "candidates": ["P6.1"]},
        QUESTIONS["snapshot-3"]: {"shown": ["P3.1"],
                                  "claims": [("Germany's solar auction drew bids for twice the capacity on offer.",
                                              "P3.1", "drew bids for twice the capacity on offer")]},
    }


def build_world(folder):
    """The invented days (recorded and approved), archive, passages, models and judge, in `folder`."""
    from .reference import approve, record_version

    folder = Path(folder)
    days = folder / "days"
    days.mkdir(parents=True)
    archive, corpus = build_archive(folder)
    (days / "development.json").write_text(json.dumps({"part": "development", "days": invented_days()}, indent=1))
    for part in ("held_out", "older"):
        (days / f"{part}.json").write_text(json.dumps({"part": part, "days": []}))
    (days / "model.json").write_text(json.dumps({"model": "fake-model"}))
    record_version("Invented days for the demo", folder=days)
    approve("development", "the demo", folder=days)
    judge = ScriptedJudge(wrong={"uk-fuel-prices fact 2.": "4.1%"}, unsupported=["driven by"], outcomes={"uk-cpi-may": [("3.4%", 1), ("overstated", 2),
                                                                              ("3.5%", 0)]})

    def models_for(day, kind, withheld):
        return fake_models(corpus, questions=QUESTIONS, answers=research_answers(), unpaid=UNPAID, withheld=withheld)
    return {"days": days, "archive": archive, "corpus": corpus, "models_for": models_for, "judge": judge,
            "model_name": "fake-model"}
