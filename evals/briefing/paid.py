"""The paid pass: real briefing models for each run, a real judge, and a hard cap on the whole pass.

Each run (a day's archive or production run) gets the night's real models (scripts/briefing/models.py: make_models)
made against that run's own NightSpend, the one make_briefing plans on, in that run's own store under the result
folder, so the two runs of a day and two passes never share a record or reuse what another bought. The archive run's
research reads the archive's full index (keyword index and Chroma beside the archive, as the scorer's passage corpus
is); the production run's reads the public index the nightly run reads, withholding every publisher outside the
nightly sources as well.

The judge (ModelJudge) is one model, named on the command line, called through a metered client that waits at most
JUDGE_TIMEOUT_SECONDS for an answer. `--most` is the pass's one maximum. The judge's share of it is fixed at the most
the judge could spend (most_it_could_spend), and a judge call whose reservation could pass that share is refused, which
stops the pass. The nights get what is left, checked night by night against what they really spent: before each run's
night starts, the pass refuses to start it if what it has spent so far (the nights' records and the judge's, on disk),
plus that night's whole $0.10 and the judge's unspent share, could pass `--most`. It then stops, saves what was scored
and says in the report where and why it stopped. A `--most` below the nights' maximum is allowed: the pass then stops
before any night that could take it past the cap. The judge's spend is saved as it goes (JudgeSpend, in
judge-spend.json in the pass's result folder), the way each night's is, so a killed pass keeps its record.

One pass at a time: the pass holds the archive's writer lock (scripts/daily/checkout.py: archive_lock) from start to
end, as the nightly run does, and refuses at once (Busy) if another run holds it. It does not wait for a Mac check-out
as the nightly run does: it only reads the archive. Nights running at the same moment do
not see each other's spending, so none may. Inside the pass, the nights run one after another (run.score_part).

The model version is frozen for the pass (Versions): every reply's reported model is recorded, and the pass stops the
same way after a run whose replies reported an unexpected briefing model or a version other than the pass's first,
for the briefing or the judge. That run itself finished and is saved, but left out of the figures, and the report
names it.

With --archive a pass reads and writes a folder of its own: separate_folder refuses anything it would write under
data/, and matching_folder refuses a folder whose corpus, keyword indexes or Chroma do not belong to its archive.

Nothing here runs until Karim says yes to a paid run.
"""

from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3
from threading import Lock
from time import sleep

from scripts.briefing import money, screening
from scripts.daily.checkout import archive_lock, lock_path, writer_lock
from scripts.daily.spend import CapReached, price
from scripts.ingestion.storage import ROOT
from scripts.rag_assistant.research_agent.utils.models import ANSWER_MODEL, set_escalation_model
from scripts.retrieval.corpus import corpus_path
from scripts.retrieval.index import archive_index, public_corpus_path, public_index
# keyword's own checks: a digest of a catalog's rows, and whether a generation's model is whole
from scripts.retrieval.keyword import ARCHIVE, _corpus_digest, _model_intact, open_catalog
from scripts.retrieval.rerank import MissingKeyError, cohere_client

from . import judge as judging
from .reference import HERE
from .run import (JUDGE_SPEND, NIGHTLY, RUN_KINDS, KeyRefused, NightModels, PassStopped, Refused, checksums, key_refused,
                  load_part, recent_archive, saved_nights, score_part)

# Reasoning tokens count towards it: the answers are short JSON, but a reasoning model may think for thousands of
# tokens first, and an answer cut off at the limit cannot be read. At gpt-6-luna's price a call reserves at most $0.004
# of output.
JUDGE_MAX_OUTPUT_TOKENS = 8000
# The largest request the judge is sent, counted as the metered client counts it (a token per byte of the body). The
# judge reads the briefing's items with the claims and quotes they rest on, whose size the briefing decides, so without
# a limit no call has a most. A request over it is not sent and the answer counts as unreadable. At gpt-6-luna's price
# it reserves at most $0.0048 of input.
JUDGE_MAX_REQUEST_BYTES = 48_000
# How long a judge call may wait for its answer, instead of the OpenAI client's ten minutes: a reply is sent whole, and
# 8,000 tokens take about 230 seconds at 35 tokens a second, slower than the answer model has been seen to write.
JUDGE_TIMEOUT_SECONDS = 240
# The waits, in seconds, before a judge call the provider failed (money.PASSING: a timeout, a lost connection,
# overload, a server error) is tried again: its night is already paid for, and one failed call would end the whole
# pass. Each try is reserved like any call, and one that failed keeps its reservation, so the judge can still never
# pass its share.
JUDGE_WAITS = (5, 30)
JUDGE_FORMAT = "briefing-judge-spend/1"
MARGIN = 1e-9  # for float sums, not for spending


def judge_call_most(model):
    """The most one judge call can cost: its largest request and every output token it may write."""
    return price(model, JUDGE_MAX_REQUEST_BYTES, JUDGE_MAX_OUTPUT_TOKENS)


class JudgeSpend(money.SpendRecord):
    """What the judge has spent in this pass, against its share of the pass's cap, saved as it goes the way a night's
    spend is (money.SpendRecord): each call planned at its most and written, fsynced, before it is sent
    (explanations.metered_client calls `reserve` and `settle`), refused if it could pass the share, and settled once
    its cost is known. A call that never ended counts at its most. It pays for nothing until `open` opens its record
    in the pass's result folder."""

    @property
    def share(self):
        return self.cap

    def open(self, path):
        """Keep the record at `path`, written now if it is new, so every pass has one even if the judge never pays."""
        self.load(path)
        if not self.path.exists():
            self._save()
        return self

    def reserve(self, model, most):
        with self.lock:
            if self.path is None:
                raise CapReached("A judge call before the pass opened the judge's spend record was refused.")
            if self.unreadable:
                raise CapReached(f"The judge's call was refused: {self.unreadable}.")
            if self.spent() + most > self.cap + MARGIN:
                raise CapReached(f"The judge's ${self.cap} share of the pass's cap could be passed: "
                                 f"${self.spent():.6f} spent, up to ${most:.6f} for the next {model} call.")
            self.steps.append({"stage": "judge", "for": model, "most": round(most, 9), "cost": None})
            self._save()

    def settle(self, model, most, cost):
        """Replace a call's reservation with its cost. A call whose cost is never known keeps the reservation."""
        with self.lock:
            step = next((step for step in self.steps if step["cost"] is None and step["for"] == model
                         and step["most"] == round(most, 9)), None)
            if step is not None:
                step["cost"] = round(cost, 9)
                self._save()

    def record(self):
        return {"format": JUDGE_FORMAT, "share": self.cap, "dollars": round(self.spent(), 9), "steps": self.steps}

    def summary(self):
        """What the pass's result says of the judge's spend."""
        by_model = {}
        for step in self.steps:
            by_model[step["for"]] = by_model.get(step["for"], 0.0) + self.cost(step)
        return {"share": round(self.cap, 6), "spent": round(self.spent(), 6),
                "by_model": {model: round(dollars, 6) for model, dollars in by_model.items()},
                "record": JUDGE_SPEND, "unreadable": self.unreadable}


class Versions:
    """The model versions the pass's replies report, frozen for the pass. The briefing's must be `expected`
    (model.json's model) or that name with a dated suffix; OpenAI lists no dated snapshot of gpt-6-luna, so the name
    is what is called, and a reply naming anything else, or a version other than the pass's first, sets `stop`. The
    judge is another model: any name, but one for the whole pass."""

    def __init__(self, expected):
        self.expected, self.seen, self.lock = expected, {"briefing": [], "judge": []}, Lock()
        self.stop = self.changed = None  # why the pass must stop, and whose version it was: "briefing" or "judge"

    def briefing(self, reported):
        self.note("briefing", reported)
        if not re.fullmatch(rf"{re.escape(self.expected)}(-\d{{4}}-\d{{2}}-\d{{2}})?", str(reported)):
            self.stopping("briefing", f"a briefing reply reported {reported}, which is neither {self.expected} nor a "
                                      f"dated snapshot of it")

    def judge(self, reported):
        self.note("judge", reported)

    def note(self, who, reported):
        with self.lock:
            if reported not in self.seen[who]:
                self.seen[who].append(reported)
            seen = list(self.seen[who])
        if len(seen) > 1:
            name = "briefing model" if who == "briefing" else "judge's model"
            self.stopping(who, f"the {name} changed partway through the pass: its replies reported "
                               f"{', then '.join(map(str, seen))}")

    def stopping(self, who, why):
        with self.lock:
            if not self.stop:  # the first reason stands
                self.stop, self.changed = why, who

    def record(self):
        """The version of each (the first reply's), and every one seen."""
        return {"expected": self.expected,
                "briefing": next(iter(self.seen["briefing"]), None), "judge": next(iter(self.seen["judge"]), None),
                "briefing_seen": list(self.seen["briefing"]), "judge_seen": list(self.seen["judge"])}


class PassGuard:
    """The whole pass's one maximum, `most`: the judge keeps `judge_share` of it, and the nights get what their real
    spend leaves, checked before each night starts; and, when given, the versions its replies report, which stop the
    pass after the run that saw a wrong one."""

    def __init__(self, most, judge_share, versions=None):
        self.most, self.nights, self.versions = most, {}, versions
        self.judge = JudgeSpend(round(judge_share, 9))

    def begin(self, folder):
        """The pass's result folder exists: the judge's spend record is kept in it."""
        self.judge.open(Path(folder) / JUDGE_SPEND)

    def judge_spent(self):
        """The judge's spend as its record on disk holds it."""
        if self.judge.path is None:
            return self.judge.spent()
        return JudgeSpend(self.judge.share).load(self.judge.path).spent()

    def spent(self):
        return sum(self.nights.values()) + self.judge_spent()

    def why_not_start(self):
        """Why the next night may not start, or None if it may."""
        unspent = max(0.0, self.judge.share - self.judge_spent())
        could = self.spent() + money.CAP + unspent
        if could > self.most + MARGIN:
            return (f"the pass's ${self.most} cap could be passed: ${self.spent():.6f} spent so far, up to "
                    f"${money.CAP:.2f} for the next night and ${unspent:.6f} of the judge's share unspent")
        return None

    def night_ended(self, run, dollars):
        self.nights[run] = dollars

    def problem(self):
        """Why the pass must stop after the run that just ended, or None."""
        return self.versions.stop if self.versions else None

    def reported(self):
        """The versions the replies reported, or None when they are not tracked."""
        return self.versions.record() if self.versions else None

    def record(self):
        return {"most": self.most, "spent": round(self.spent(), 6),
                "nights": {run: round(dollars, 6) for run, dollars in self.nights.items()},
                "judge": self.judge.summary()}


class ModelJudge:
    """The judge's four calls (judge.py) answered by one model. An answer that is not JSON, or was cut off, is
    returned as {"unreadable": why} for the runner to record; it is never guessed, and so is an input too long to send
    (JUDGE_MAX_REQUEST_BYTES). A call the provider fails is tried again after each of JUDGE_WAITS, every try reserved
    (the client itself never retries, so nothing is sent unreserved); one that keeps failing, any other error, or a
    call the judge's share refuses stops the pass (PassStopped)."""

    def __init__(self, client, model):
        self.client, self.name = client, model

    def facts(self, items, entry):
        return self.ask("facts", {"items": items, "entry": entry})

    def items(self, items):
        return self.ask("items", {"items": items})

    def outcome(self, items, listed):
        return self.ask("outcome", {"items": items, "listed": listed})

    def source(self, item, fact, words):
        return self.ask("source", {"item": item, "fact": fact, **({"words": words} if words else {})})

    def ask(self, call, payload):
        # Screened as everything the briefing sends a model is: personal data redacted, and an input holding text that
        # tries to give the model instructions is not sent at all.
        shown = screening.for_model(payload)
        if shown is None:
            return {"unreadable": "not sent: the judge's input holds text that tries to give a model instructions"}
        text = screening.model_input(shown)
        if (size := money.request_bytes(judging.INSTRUCTIONS[call], text)) > JUDGE_MAX_REQUEST_BYTES:
            return {"unreadable": f"not sent: its request could be {size:,} bytes, over the judge's "
                                  f"{JUDGE_MAX_REQUEST_BYTES:,}"}
        response = self.sent(call, text)
        text = response.output_text or ""
        if response.status != "completed":
            return {"unreadable": f"the judge's answer was {response.status} (at most {JUDGE_MAX_OUTPUT_TOKENS} "
                                  f"output tokens): {text[:500]!r}", "answer": text}
        try:
            return json.loads(screening.unfenced(text))
        except ValueError:
            return {"unreadable": f"the judge's answer was not JSON: {text[:500]!r}", "answer": text}

    def sent(self, call, text):
        """The provider's response to one call, tried again when the provider fails it; else PassStopped."""
        for tries, wait in enumerate((*JUDGE_WAITS, None), 1):
            try:
                return self.client.responses.create(
                    model=self.name, instructions=judging.INSTRUCTIONS[call], input=text,
                    max_output_tokens=JUDGE_MAX_OUTPUT_TOKENS, store=False)
            except Exception as error:
                if capped := money.cap_reached_inside(error):
                    raise PassStopped(str(capped)) from error
                if refused := key_refused(error, f"the judge's {call} call"):
                    raise KeyRefused(f"{refused}; nothing more was called") from error
                if wait is None or not isinstance(error, money.PASSING):
                    raise PassStopped(f"the judge's {call} call failed{f' {tries} times' if tries > 1 else ''}: "
                                      f"{type(error).__name__}: {error}") from error
            sleep(wait)


def make_judge(model, spend, *, transport=None, seen=None):
    """The real judge: `model` through a metered client against the judge's `spend` (JudgeSpend); `seen` is told
    the model each reply reports. Tests pass a mock `transport`."""
    from scripts.daily.explanations import metered_client

    return ModelJudge(metered_client(spend, transport=transport, seen=seen, timeout=JUDGE_TIMEOUT_SECONDS), model)


# The paid pass


def models_for(indexes, seen=None):
    """`models_for(day, kind, withheld)` for score_part: each run's real models, made when its night starts against
    that run's own NightSpend (the same one make_briefing plans on), reading its kind's index in `indexes` without
    `withheld`. `seen` is told the model each reply reports."""

    def made(day, kind, withheld):
        reranks = RerankWatch()

        def make(spend):
            from scripts.briefing.models import make_models  # only a paid run loads the real models

            return make_models(indexes[kind], lambda: withheld, spend, seen=seen, rerank_client=reranks)
        return NightModels(ANSWER_MODEL, make, indexes[kind], priced_as=ANSWER_MODEL, reranks=reranks)
    return made


class CohereKeyRefused(KeyRefused, MissingKeyError):
    """Cohere refused the key. It is a MissingKeyError too, which the night's reranker passes on (a key the night
    cannot use), so the question stops there instead of going on with the fused order."""


class RerankWatch:
    """The Cohere client one run's research reranks through, counting its searches (a month search reranks once per
    month, so counts once per month) and those whose reranking failed. The night's reranker (money.briefing_reranker)
    keeps the fused order when a rerank fails, which is right for a real night, but a pass with a wrong key, a rate
    limit or an outage would then look normal and its weaker results be blamed on the briefing; the counts go beside
    the run's figures and can stop the pass (run.reranking_stop). The night sends a rerank Cohere failed once more: the
    same request right after such a failure is that search's second try, not another search, and the search counts as
    failed only if this one fails too. `lost` holds the request a second try may follow. A refused key goes into
    `refused`, which run_day shares with the night's other models, so nothing more is sent to anyone. `make()` gives
    the real client, at the first search, as the night makes it."""

    def __init__(self, make=None, counts=None, refused=None, lost=None):
        self.make, self.client = make or (lambda: cohere_client()), None  # looked up at the first search
        self.counts = counts if counts is not None else {"searches": 0, "failed": 0, "errors": []}
        self.refused = refused if refused is not None else []
        self.lost = lost if lost is not None else []

    def rerank(self, **request):
        second = self.lost == [request]
        self.lost.clear()
        if second:  # the first try's failure is taken back, and counted again if this one fails too
            self.counts["failed"] -= 1
            del self.counts["errors"][self.counts["failed"]:]
        else:
            self.counts["searches"] += 1
        if self.refused:
            self.failed(self.refused[0])
            raise CohereKeyRefused(self.refused[0])
        try:
            response = self.real().rerank(**request)
        except Exception as error:
            self.failed(f"{type(error).__name__}: {error}")
            if why := key_refused(error, "reranking"):
                self.refused.append(why)
                raise CohereKeyRefused(why) from error
            if not second and money.cohere_failed(error):
                self.lost.append(request)
            raise
        if not complete(response, request):  # the night's reranker will refuse it and keep the fused order
            self.failed("Cohere returned an incomplete or invalid ranking")
        return response

    def real(self):
        if self.client is None:
            self.client = self.make()
        return self.client

    def failed(self, why):
        self.counts["failed"] += 1
        if len(self.counts["errors"]) < 3:
            self.counts["errors"].append(why)

    @property
    def with_raw_response(self):
        """The same counts, for the call that reads the gateway's cost header (rerank.rerank_passages)."""
        return RerankWatch(lambda: self.real().with_raw_response, self.counts, self.refused, self.lost)


def complete(response, request):
    """Whether Cohere's answer ranks each kept document once, as rerank.rerank_passages checks it."""
    try:
        positions = [row.index for row in getattr(response, "data", response).results]
    except (AttributeError, TypeError):
        return False
    limit = min(request["top_n"], len(request["documents"]))
    return len(positions) == limit == len(set(positions)) and all(0 <= i < len(request["documents"]) for i in positions)


def data_folders(root=ROOT):
    """The data folders a pass with --archive must never write to: the checkout's own and, when it is a git worktree
    (its .git a file naming the main repository's worktrees/<name> folder), the main checkout's too, where the real
    archive and indexes live."""
    folders = [root / "data"]
    git = root / ".git"
    if git.is_file() and (line := git.read_text().strip()).startswith("gitdir:"):
        named = (root / line.removeprefix("gitdir:").strip()).resolve()  # git may write it relative to the worktree
        folders.append(named.parents[2] / "data")
    return folders


def indexes_of(archive):
    """The archive's full and public index, each with the passage corpus it was built from."""
    return ((archive_index(archive), corpus_path(archive)), (public_index(archive), public_corpus_path(archive)))


def separate_folder(archive, out, data=None):
    """What a pass with --archive writes, by name, or Refused if any of it lies under the `data` folders
    (data_folders() by default): the results (each run's store and the judge's spend are inside them), the archive's
    writer lock and check-out file, each keyword index's lock, and each index's Chroma folder, which Chroma's client
    may write to as it opens it. Checked before anything is opened."""
    archive = Path(archive)
    writes = {"results": Path(out), "the archive's writer lock": Path(writer_lock(archive).lock_file),
              "its check-out file": lock_path(archive)}
    for index, _ in indexes_of(archive):
        writes[f"the {index.name} keyword index's lock"] = Path(f"{index.keywords}.lock")
        writes[f"the {index.name} index's Chroma folder"] = index.chroma
    data = [Path(each).resolve() for each in (data_folders() if data is None else data)]
    inside = [f"{what} ({path})" for what, path in writes.items() if any(lies_in(path, each) for each in data)]
    if inside:
        raise Refused(f"with --archive nothing may be written under {' or '.join(map(str, data))}: "
                      f"{'; '.join(inside)}")
    return writes


def lies_in(path, folder):
    """Whether `path` is `folder` or inside it as the filesystem sees it. The path is resolved first (`..` and links,
    dangling ones too, are followed; the spelling is kept), then one of its existing ancestors must be the same folder
    (same device and inode), so other capitals on a case-insensitive volume and the /System/Volumes/Data spelling of
    a macOS firmlink are caught. A folder that does not exist is compared by name, without regard to capitals."""
    path, folder = Path(path).resolve(), Path(folder).resolve()
    if not folder.is_dir():
        return Path(str(path).casefold()).is_relative_to(Path(str(folder).casefold()))
    return any(each.exists() and os.path.samefile(each, folder) for each in (path, *path.parents))


def whole(directory, passages):
    """keyword._model_intact, with a file empty or cut short (which it raises on) counted as not whole."""
    try:
        return _model_intact(directory, passages)
    except (OSError, EOFError, ValueError, TypeError, KeyError, IndexError, AttributeError):
        return False


# Vectors read back from each Chroma collection to check they are its corpus's passages, spread over the corpus.
VECTOR_SAMPLE = 50


def matching_folder(archive):
    """How many passages and vectors the archive's full and public index hold, or Refused unless every piece beside
    the archive belongs to it: the archive is recent enough (run.recent_archive), and for each index its passage
    corpus, keyword index and Chroma collection exist, every passage's snapshot is in the archive with the same
    content hash and URL (as research's lookups require), the keyword index's CURRENT names a generation folder holding
    its catalog, the catalog is an exact copy of the corpus (its digest, so text changed under the same ids is caught)
    and the model is whole and scores that many passages, and the collection holds a vector for each passage by count,
    with a sample of them read back carrying the corpus's snapshot and content hash. About half a minute on the real
    folder; nothing is written outside the folder's own keyword locks and Chroma."""
    archive = Path(archive)
    recent_archive(archive)
    return {index.name: matching_index(archive, index, corpus) for index, corpus in indexes_of(archive)}


def read_only(path):
    return sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)


def matching_index(archive, index, corpus):
    """One index's passages and vectors, or Refused unless its pieces belong to the archive (matching_folder)."""
    name = index.name
    if not corpus.is_file():
        raise Refused(f"the {name} index has no passage corpus at {corpus}")
    if not index.keywords.is_file():
        raise Refused(f"the {name} index has no keyword index at {index.keywords}")
    try:
        current = index.keywords.read_text().strip()
    except UnicodeDecodeError:
        current = None
    # A generation is named as keyword_index_destination names it; anything else (empty, `..`, a path) is refused.
    if not current or not re.fullmatch(r"[0-9a-f]{32}", current) or not (
            index.keywords.parent / current / "passages.sqlite3").is_file():
        raise Refused(f"the {name} keyword index's CURRENT names no generation with a catalog: {current!r}")
    with closing(read_only(corpus)) as db:
        try:
            passages = db.execute("SELECT count(*) FROM passages").fetchone()[0]
            corpus_digest = _corpus_digest(db)
        except sqlite3.Error as error:  # empty or damaged, after a full disk or a power cut
            raise Refused(f"the {name} index's passage corpus {corpus} cannot be read: {error}") from error
        with open_catalog(index.keywords) as (directory, catalog):
            try:
                catalog_digest = _corpus_digest(catalog)
            except sqlite3.Error as error:
                raise Refused(f"the {name} keyword index's catalog in {directory} cannot be read: {error}") from error
            if catalog_digest != corpus_digest:
                raise Refused(f"the {name} keyword index was not built from its corpus {corpus}")
            if not whole(directory, passages):  # a missing file would only give no keyword results
                raise Refused(f"the {name} keyword index is not whole: its model in {directory} lacks a file, cannot "
                              f"be read or does not score its {passages} passages")
        db.execute("ATTACH ? AS archive", (f"{archive.resolve().as_uri()}?mode=ro",))
        strays = db.execute(
            "SELECT count(DISTINCT snapshot_id) FROM passages AS p WHERE NOT EXISTS (SELECT 1 FROM archive.snapshots "
            "AS s WHERE s.id = p.snapshot_id AND s.content_hash = json_extract(p.metadata, '$.content_hash') "
            "AND s.url = json_extract(p.metadata, '$.canonical_url'))").fetchone()[0]
        if strays:
            raise Refused(f"{strays} snapshot{'s' * (strays > 1)} of the {name} corpus "
                          f"{'are' if strays > 1 else 'is'} not in the archive {archive} as indexed")
        step = max(1, passages // VECTOR_SAMPLE)
        sample = {key: json.loads(meta) for key, meta in db.execute(
            "SELECT id, metadata FROM passages WHERE position % ? = 0 LIMIT ?", (step, VECTOR_SAMPLE))}
    vectors, stored = vectors_of(index, list(sample))
    if vectors != passages:
        raise Refused(f"the {name} Chroma collection holds {vectors} vectors for {passages} passages")
    wrong = [key for key, meta in sample.items()
             if key not in stored or any(stored[key].get(field) != meta.get(field)
                                         for field in ("snapshot_id", "content_hash"))]
    if wrong:
        raise Refused(f"{len(wrong)} of {len(sample)} sampled vectors of the {name} Chroma collection are not its "
                      f"corpus's passages (first: {wrong[0]})")
    return {"passages": passages, "vectors": vectors}


def vectors_of(index, ids):
    """How many vectors the index's Chroma collection holds, and the metadata stored with these ids. A folder without
    Chroma's database is refused before Chroma's client could make one."""
    import chromadb

    if not (index.chroma / "chroma.sqlite3").is_file():
        raise Refused(f"the {index.name} index has no Chroma folder at {index.chroma}")
    with closing(chromadb.PersistentClient(path=str(index.chroma))) as client:
        try:
            collection = client.get_collection(index.collection)
        except chromadb.errors.NotFoundError as error:
            raise Refused(f"the {index.name} index has no Chroma collection {index.collection} "
                          f"in {index.chroma}") from error
        found = collection.get(ids=ids, include=["metadatas"]) if ids else {"ids": [], "metadatas": []}
        return collection.count(), dict(zip(found["ids"], found["metadatas"], strict=True))


def judge_calls(days):
    """The most judge calls a pass of these days is given room for: in each run, one facts call and one source call per
    required entry whose evidence has a level, one items call and one call per listed correction or source error. A run
    with no finished item calls none of them, and a source call is made only for a wrong fact, so most passes make far
    fewer. An entry with several wrong facts asks one of each, which the unused room pays for."""
    per_kind = sum(sum(2 for entry in day["items"] if entry["required"]
                      and entry["evidence"]["availability"] != "unknown")
                  + 1 + len(day.get("source_corrections", [])) + len(day.get("source_errors", [])) for day in days)
    return per_kind * len(RUN_KINDS)


def most_it_could_spend(part, *, judge_model, folder=HERE, repo, earlier=None, nightly=NIGHTLY, archive=ARCHIVE,
                        corpus=None):
    """What a pass of this part could spend at most, before anything is called; the part's refusals (run.load_part)
    are raised here. Every night counts at its whole $0.10: a restraint day's picking may still pick, and the night
    then goes on (quiet_result only reports it afterwards), and an empty day's list is known only once it is replayed,
    a list that is not quiet being briefed like any other. The judge counts at its most calls (judge_calls), each at
    its most (judge_call_most), even those whose answer is kept; without `judge_model` it is not priced (None). `lowest` is the smallest `--most` a
    pass may be given: one night and the judge's most. Nights taken from the result in `earlier` (run.saved_nights,
    given back as `saved`) cost nothing again; they must have read this `archive` and `corpus`."""
    days, version = load_part(part, folder, model_name=ANSWER_MODEL, repo=repo)
    saved = saved_nights(earlier, part, days, model_name=ANSWER_MODEL, repo=repo, nightly=nightly,
                         fingerprint=version["fingerprint"],
                         read=checksums(archive, corpus or corpus_path(Path(archive)))) if earlier else None
    runs, calls = len(days) * len(RUN_KINDS), judge_calls(days)
    to_make = runs - (len(saved.runs) if saved else 0)
    nights = to_make * money.CAP
    each = judge_call_most(judge_model) if judge_model else None
    judge = calls * each if each is not None else None
    total = nights + judge if judge is not None else None
    lowest = min(1, to_make) * money.CAP + judge if judge is not None else None
    return {"runs": runs, "to_make": to_make, "saved": saved, "nights": nights, "judge_calls": calls, "judge_call_most": each, "judge": judge,
            "total": total, "lowest": lowest}


def score_paid(part, *, judge_model, most, out, repo, folder=HERE, archive=ARCHIVE, corpus=None, transport=None,
               nightly=NIGHTLY, separate=False, earlier=None):
    """One paid pass of a part; returns its result folder. The archive run's research reads the archive's full index
    (the one the passage corpus beside the archive belongs to); the production run's reads the public index, as the
    nightly run's does (scripts/daily/run.py), with the non-nightly publishers withheld as well. The judge's share of
    `most` is the most it could spend. The whole pass holds the archive's writer lock and raises Busy at once, before
    anything is made or called, if another run holds it. Tests pass a mock `transport` for the judge's provider and
    their own `nightly` sources, so they do not depend on which sources are paused now. With `separate` (--archive),
    the archive's folder is the pass's own: refused before anything is opened if anything the pass writes would lie
    under data/ (separate_folder), then unless its pieces belong to the archive (matching_folder), and the corpus is
    always the one beside it. With `earlier` (--from), a result folder, the nights saved in it that may be taken
    (run.saved_nights) are graded again instead of being made and paid for again, and only the others are made, by the
    model version that made those; the judge is asked only for the answers it has not given readably (kept.py), and
    must still be the version that gave the others."""
    archive = Path(archive)
    set_escalation_model(None)  # every night answers with model.json's model alone, whatever .env says
    if separate:
        if corpus is not None and Path(corpus) != corpus_path(archive):
            raise Refused(f"with --archive the corpus is the one beside the archive, not {corpus}")
        separate_folder(archive, out)
    with archive_lock(archive):
        versions = Versions(ANSWER_MODEL)  # run.load_part checks it is model.json's model
        planned = most_it_could_spend(part, judge_model=judge_model, folder=folder, repo=repo, earlier=earlier,
                                      nightly=nightly, archive=archive, corpus=corpus)
        saved = planned["saved"]
        if saved:
            before, judged = saved.manifest.get("reported_versions") or {}, saved.manifest["judge"]
            if made_by := before.get("briefing"):
                versions.briefing(made_by)
            if (judged["name"], judged["prompt_version"]) == (judge_model, judging.PROMPT_VERSION) and before.get("judge"):
                versions.judge(before["judge"])
        guard = PassGuard(most, planned["judge"], versions)
        if planned["to_make"]:
            try:
                cohere_client()  # read, not sent: without a key every search would fail, so nothing is run
            except MissingKeyError as error:
                raise Refused(f"no Cohere key: {error}") from error
        if separate:
            matching_folder(archive)  # again under the lock, so nothing can change it between the check and the pass
        indexes = {"archive": archive_index(archive), "production": public_index(archive)}
        return score_part(part, folder=folder, archive=archive, corpus=corpus or corpus_path(archive),
                          models_for=models_for(indexes, seen=versions.briefing),
                          judge=make_judge(judge_model, guard.judge, transport=transport, seen=versions.judge),
                          out=out, repo=repo, model_name=ANSWER_MODEL, guard=guard, nightly=nightly, saved=saved)
