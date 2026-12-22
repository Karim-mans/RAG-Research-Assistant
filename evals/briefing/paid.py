"""The paid pass: real briefing models for each run, a real judge, and a hard cap on the whole pass.

Each run (a day's archive or production run) gets the night's real models (scripts/briefing/models.py: make_models)
made against that run's own NightSpend, the one make_briefing plans on, in that run's own store under the result
folder, so the two runs of a day and two passes never share a record or reuse what another bought. The archive run's
research reads the archive's full index (keyword index and Chroma beside the archive, as the scorer's passage corpus
is); the production run's reads the public index the nightly run reads, withholding every publisher outside the
nightly sources as well.

The judge (ModelJudge) is one model, named on the command line, called through a metered client against its own
spend with its own hard cap (JUDGE_CAP). The pass's cap (`--most`) covers both: before each run's night starts, the
pass refuses to start it if what the pass has spent so far, plus that night's whole cap and what the judge may still
spend, could pass it. It then stops, saves what was scored and says in the report where and why it stopped.

The model version is frozen for the pass (Versions): every reply's reported model is recorded, and the pass stops the
same way after a run whose replies reported an unexpected briefing model or a version other than the pass's first,
for the briefing or the judge. That run itself finished and is saved, but left out of the figures, and the report
names it.

Nothing here runs until Karim says yes to a paid run.
"""

import json
import re
from pathlib import Path
from threading import Lock

from scripts.briefing import money, screening
from scripts.daily.spend import CapReached
from scripts.rag_assistant.research_agent.utils.models import ANSWER_MODEL
from scripts.retrieval.corpus import corpus_path
from scripts.retrieval.index import archive_index, public_index
from scripts.retrieval.keyword import ARCHIVE

from . import judge as judging
from .reference import HERE
from .run import RUN_KINDS, NightModels, PassStopped, load_part, score_part

# The judge's own hard cap for one pass. The review page's estimate for development is about 66 calls, $0.04 likely
# and $0.13 at most; this leaves room for a dearer judge model, and its whole amount counts against the pass's cap.
JUDGE_CAP = 0.50
# Reasoning tokens count towards it: the answers are short JSON, but a reasoning model may think for thousands of
# tokens first, and an answer cut off at the limit cannot be read. At gpt-6-luna's price a call reserves at most $0.004
# of output.
JUDGE_MAX_OUTPUT_TOKENS = 8000
MARGIN = 1e-9  # for float sums, not for spending


class JudgeSpend:
    """What the judge has spent in this pass, against its own hard cap: each call reserved at its most before it is
    sent (explanations.metered_client calls `reserve` and `settle`), refused if it could pass the cap."""

    def __init__(self, cap=JUDGE_CAP):
        self.cap, self.by_model, self.lock = cap, {}, Lock()

    @property
    def spent(self):
        return sum(self.by_model.values())

    def remaining(self):
        return max(0.0, self.cap - self.spent)

    def reserve(self, model, most):
        with self.lock:
            if self.spent + most > self.cap + MARGIN:
                raise CapReached(f"The judge's ${self.cap} cap could be passed: ${self.spent:.6f} spent, up to "
                                 f"${most:.6f} for the next {model} call.")
            self.by_model[model] = self.by_model.get(model, 0.0) + most

    def settle(self, model, most, cost):
        """Replace a call's reservation with its cost. A call whose cost is never known keeps the reservation."""
        with self.lock:
            self.by_model[model] = self.by_model.get(model, 0.0) + cost - most

    def record(self):
        return {"cap": self.cap, "spent": round(self.spent, 6),
                "by_model": {model: round(dollars, 6) for model, dollars in self.by_model.items()}}


class Versions:
    """The model versions the pass's replies report, frozen for the pass. The briefing's must be `expected`
    (model.json's model) or that name with a dated suffix; OpenAI lists no dated snapshot of gpt-6-luna, so the name
    is what is called, and a reply naming anything else, or a version other than the pass's first, sets `stop`. The
    judge is another model: any name, but one for the whole pass."""

    def __init__(self, expected):
        self.expected, self.seen, self.stop, self.lock = expected, {"briefing": [], "judge": []}, None, Lock()

    def briefing(self, reported):
        self.note("briefing", reported)
        if not re.fullmatch(rf"{re.escape(self.expected)}(-\d{{4}}-\d{{2}}-\d{{2}})?", str(reported)):
            self.stopping(f"a briefing reply reported {reported}, which is neither {self.expected} nor a dated "
                          f"snapshot of it")

    def judge(self, reported):
        self.note("judge", reported)

    def note(self, who, reported):
        with self.lock:
            if reported not in self.seen[who]:
                self.seen[who].append(reported)
            seen = list(self.seen[who])
        if len(seen) > 1:
            name = "briefing model" if who == "briefing" else "judge's model"
            self.stopping(f"the {name} changed partway through the pass: its replies reported "
                          f"{', then '.join(map(str, seen))}")

    def stopping(self, why):
        with self.lock:
            self.stop = self.stop or why  # the first reason stands

    def record(self):
        """The version of each (the first reply's), and every one seen."""
        return {"expected": self.expected,
                "briefing": next(iter(self.seen["briefing"]), None), "judge": next(iter(self.seen["judge"]), None),
                "briefing_seen": list(self.seen["briefing"]), "judge_seen": list(self.seen["judge"])}


class PassGuard:
    """The whole pass's hard cap: the nights' spend and the judge's, checked before each night starts; and, when
    given, the versions its replies report, which stop the pass after the run that saw a wrong one."""

    def __init__(self, most, judge, versions=None):
        self.most, self.judge, self.nights, self.versions = most, judge, {}, versions

    def spent(self):
        return sum(self.nights.values()) + self.judge.spent

    def why_not_start(self):
        """Why the next night may not start, or None if it may."""
        could = self.spent() + money.CAP + self.judge.remaining()
        if could > self.most + MARGIN:
            return (f"the pass's ${self.most} cap could be passed: ${self.spent():.6f} spent so far, up to "
                    f"${money.CAP:.2f} for the next night and ${self.judge.remaining():.6f} the judge may still spend")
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
                "judge": self.judge.record()}


class ModelJudge:
    """The judge's three calls (judge.py) answered by one model. An answer that is not JSON, or was cut off, is
    returned as {"unreadable": why} for the runner to record; it is never guessed. A call the judge's cap refuses, or
    that fails, stops the pass (PassStopped): the client never retries, so a failed call is not paid twice."""

    def __init__(self, client, model):
        self.client, self.name = client, model

    def facts(self, items, entry):
        return self.ask("facts", {"items": items, "entry": entry})

    def items(self, items):
        return self.ask("items", {"items": items})

    def outcome(self, items, listed):
        return self.ask("outcome", {"items": items, "listed": listed})

    def ask(self, call, payload):
        # Screened as everything the briefing sends a model is: personal data redacted, and an input holding text that
        # tries to give the model instructions is not sent at all.
        shown = screening.for_model(payload)
        if shown is None:
            return {"unreadable": "not sent: the judge's input holds text that tries to give a model instructions"}
        try:
            response = self.client.responses.create(
                model=self.name, instructions=judging.INSTRUCTIONS[call], input=screening.model_input(shown),
                max_output_tokens=JUDGE_MAX_OUTPUT_TOKENS, store=False)
        except Exception as error:
            if capped := money.cap_reached_inside(error):
                raise PassStopped(str(capped)) from error
            raise PassStopped(f"a judge call failed ({call}): {type(error).__name__}: {error}") from error
        text = response.output_text or ""
        if response.status != "completed":
            return {"unreadable": f"the judge's answer was {response.status} (at most {JUDGE_MAX_OUTPUT_TOKENS} "
                                  f"output tokens): {text[:500]!r}"}
        try:
            return json.loads(text)
        except ValueError:
            return {"unreadable": f"the judge's answer was not JSON: {text[:500]!r}"}


def make_judge(model, spend, *, transport=None, seen=None):
    """The real judge: `model` through a metered client against the judge's own `spend` (JudgeSpend); `seen` is told
    the model each reply reports. Tests pass a mock `transport`."""
    from scripts.daily.explanations import metered_client

    return ModelJudge(metered_client(spend, transport=transport, seen=seen), model)


# The paid pass


def models_for(indexes, seen=None):
    """`models_for(day, kind, withheld)` for score_part: each run's real models, made when its night starts against
    that run's own NightSpend (the same one make_briefing plans on), reading its kind's index in `indexes` without
    `withheld`. `seen` is told the model each reply reports."""

    def made(day, kind, withheld):
        def make(spend):
            from scripts.briefing.models import make_models  # only a paid run loads the real models

            return make_models(indexes[kind], lambda: withheld, spend, seen=seen)
        return NightModels(ANSWER_MODEL, make, indexes[kind], priced_as=ANSWER_MODEL)
    return made


def most_it_could_spend(part, *, folder=HERE, repo):
    """(runs, dollars): the runs a pass of this part would make and the most it could spend, every night at its whole
    cap and the judge at its own. The part's refusals (run.load_part) are raised here, before anything is called."""
    days, _ = load_part(part, folder, model_name=ANSWER_MODEL, repo=repo)
    runs = len(days) * len(RUN_KINDS)
    return runs, runs * money.CAP + JUDGE_CAP


def score_paid(part, *, judge_model, most, out, repo, folder=HERE, archive=ARCHIVE, corpus=None, transport=None):
    """One paid pass of a part; returns its result folder. The archive run's research reads the archive's full index
    (the one the passage corpus beside the archive belongs to); the production run's reads the public index, as the
    nightly run's does (scripts/daily/run.py), with the non-nightly publishers withheld as well. Tests pass a mock
    `transport` for the judge's provider."""
    archive = Path(archive)
    judge_spend, versions = JudgeSpend(), Versions(ANSWER_MODEL)  # run.load_part checks it is model.json's model
    indexes = {"archive": archive_index(archive), "production": public_index(archive)}
    return score_part(part, folder=folder, archive=archive, corpus=corpus or corpus_path(archive),
                      models_for=models_for(indexes, seen=versions.briefing),
                      judge=make_judge(judge_model, judge_spend, transport=transport, seen=versions.judge), out=out,
                      repo=repo, model_name=ANSWER_MODEL, guard=PassGuard(most, judge_spend, versions))
