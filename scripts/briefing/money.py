"""The briefing's own spend cap: $0.10 a night, apart from ingestion's daily cap and the explanations' cap per edition.

A night is one date, the day its list was made for: every run of that night shares its record
(data/briefings/spend/<day>.json), however many times it is run again after a kill, a failure or a failed switch,
and so cannot spend the cap twice. Each nightly run has a fresh version (scripts/daily/run.py: new_version), so the
date is what joins them, as with ingestion's daily cap.

Each paid step (the picking call, one question's research, the writing call, each check or repair call) is planned at the most it can cost and
written to the record, fsynced, before it starts; once it ends its cost replaces that most. A step that never ended (a
kill) keeps counting at its most. The night's total is what ended steps cost plus what unended ones planned.

The money is split into shares, one per stage, that the stages cannot take from each other:

    picking   $0.008   the one picking call
    research  $0.060   the questions, one at a time
    writing   $0.012   the one writing call
    checking  $0.020   one check per item, its one repair, the repaired item's check and that of each shorter item made
                       of it (never spent on anything else; an item whose check or repair no longer fits is dropped,
                       never kept unchecked)

Writing's and checking's shares are set aside before anything is spent, so no picking or research can use them. A
question is planned at the most a Research Assistant answer can cost,
counting its possible fifth search; one that no longer fits in what is left of research's share is skipped and named
in the picking record's `skipped_for_money`, and one the cap stops partway ends as "capped" in the research record.

Inside a step, the real models' clients (models.make_models) reserve each call before sending it and settle it
afterwards, the same `reserve` and `settle` the prepared explanations' metered clients call
(scripts/daily/explanations.py: metered_client, MeteredCollection; reranks go through briefing_reranker below, which
reserves each request it sends), so a step can never pass its own plan. A step whose calls nobody metered keeps its
planned most as its cost.

A paid step the provider fails (PASSING: a lost connection, a timeout, a rate limit, a server error) is tried again
after each of WAITS, a question's research from its start. Each try is a step of its own, planned at its most before
it is sent, and a failed one keeps what it reserved. A try the share cannot hold is not made, and the provider's error
stands: picking's holds two tries of most lists, not three. Once one has failed all its tries, every later one of that
run gets a single try, so an outage cannot hold the night until it is stopped (night.NIGHT_SECONDS). The metered client
itself never retries: it would send calls that no step planned.

A step that ended keeps what it bought: the raw answer of a picking or writing call, the run ID of a question's
research. The night run again reuses it when its inputs are the same (`key`), instead of paying again.

A record that cannot be read counts as the whole cap spent, and is never written over, so the spend it held is not lost.

The cap is the constant below. Nothing reads it from a setting, argument or environment variable, and a record that
names another cap is not believed.
"""

from contextlib import contextmanager
from hashlib import sha256
import json
import math
import os
from pathlib import Path
from threading import Lock
from time import sleep
from types import MappingProxyType

import httpx
import openai

from scripts import gateway
from scripts.daily.spend import CapReached, price, settle_rerank
from scripts.retrieval.rerank import RERANK_MODEL, MissingKeyError, cohere_client, rerank_passages, usd_per_search

CAP = 0.10
SHARES = MappingProxyType({"picking": 0.008, "research": 0.060, "writing": 0.012, "checking": 0.020})
assert abs(sum(SHARES.values()) - CAP) < 1e-9, "the shares must add up to the cap"

# The most one question's research may cost. The Research Assistant makes its usual four searches
# (research_agent/utils/nodes.py, MAX_RETRIEVALS) and may make one open search more (nodes.OPEN_SEARCH). Each rerank
# request is reserved at one search unit, which stands unless Cohere says what it billed. Replaying the 21 saved
# investigations' calls that way, one request a search, the dearest reserved $0.0247 at its peak (an estimate: request
# sizes were not saved, taken as 4.5 bytes a token), so $0.030 holds each of them. It holds the dearest with every
# rerank failed once and sent again too, once those that rank settle at their tokens (about $0.0006 each). Research's
# $0.060 share holds two such questions, and three or four once reranks settle.
QUESTION_MOST = 0.030

# The waits, in seconds, before a paid step the provider failed is tried again, and the errors that mean it did.
WAITS = (5, 30)
PASSING = (openai.APIConnectionError, openai.RateLimitError, openai.InternalServerError)  # a timeout is the first

FORMAT = "briefing-spend/1"
SPEND = "spend"
MARGIN = 1e-9  # for float sums, not for spending


# Bytes of a request body besides its instructions and input: braces, field names, the model's name and
# max_output_tokens (about 80 today). The metered client
# (explanations.metered_client) reserves a token for every byte of the whole body, so the plan must count these too,
# or every call is refused for passing its own step's plan.
ENVELOPE_BYTES = 128


def request_bytes(instructions, text):
    """The most bytes the request carrying these texts can have, as the metered client counts it: the texts
    JSON-escaped as httpx encodes a body (UTF-8, compact), plus the envelope. MeteredClientTest fails if a client's
    body outgrows it."""
    return len(json.dumps([instructions, text], ensure_ascii=False, separators=(",", ":")).encode()) + ENVELOPE_BYTES


def call_most(model, instructions, text, max_output_tokens):
    """The most one model call can cost: a token for every byte of the request it sends (no byte-level tokenizer makes
    more), and every output token it may write."""
    return price(model, request_bytes(instructions, text), max_output_tokens)


def is_amount(value):
    """Whether a saved value is a sum of money: NaN, which passes every cap it is compared with, is not."""
    return type(value) in (int, float) and math.isfinite(value) and value >= -MARGIN


def key(*inputs):
    """A digest of what decides a paid step's answer."""
    return sha256(json.dumps(inputs, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class SpendRecord:
    """Paid steps against a cap, kept on disk: each planned at its most and written, fsynced, before it starts, its
    cost written once it ends. A step that never ended counts at its most; a record that cannot be read counts as the
    whole cap spent and is never written over. NightSpend is the night's; the briefing test's judge keeps one too
    (evals/briefing/paid.py: JudgeSpend)."""

    def __init__(self, cap):
        self.cap, self.path, self.steps, self.unreadable, self.lock = cap, None, [], None, Lock()

    def load(self, path):
        """Read the record at `path`, if there is one, and keep writing it there. Returns the record."""
        self.path = Path(path)
        if not self.path.exists():
            return self
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            steps = list(saved["steps"])
            for step in steps:
                stage, cost = step["stage"], () if step.get("cost") is None else (step["cost"],)
                if not all(map(is_amount, (step["most"], *cost, *(step.get("metered") or {}).values()))):
                    raise ValueError(f"no sum of money in the {stage} step")
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:  # unknown spend must not read as none
            self.unreadable = f"{self.path} cannot be read ({type(error).__name__}), so the whole cap counts as spent"
            return self
        self.steps = steps
        return self

    @staticmethod
    def cost(step):
        """An ended step's cost, else the most it planned."""
        return step["most"] if step.get("cost") is None else step["cost"]

    def spent(self, stage=None):
        if self.unreadable:
            return self.cap
        return sum(self.cost(step) for step in self.steps if stage in (None, step["stage"]))

    def _save(self):
        if self.unreadable:
            return  # never write over what could not be read
        self.path.parent.mkdir(parents=True, exist_ok=True)
        partial = self.path.with_suffix(".partial")
        with open(partial, "w", encoding="utf-8") as out:
            json.dump(self.record(), out, ensure_ascii=False, indent=1)
            out.flush()
            os.fsync(out.fileno())  # on disk before the call goes out, so a kill straight after it does not lose it
        partial.replace(self.path)

    def record(self):
        raise NotImplementedError


class NightSpend(SpendRecord):
    """What one night's briefing has spent, by step, against the cap."""

    def __init__(self, store, night):
        """`night` is the night's date as its list gives it (listing["day"]), not the run's version."""
        super().__init__(CAP)
        self.night, self.current, self.outage = night, None, False
        self.load(Path(store) / SPEND / f"{night}.json")

    # What is left

    def room(self, stage):
        """What a stage may still spend: what is left of its share, and of the cap."""
        return max(0.0, min(SHARES[stage] - self.spent(stage), CAP - self.spent()))

    def why_not(self, stage, most):
        """Why a new step of this stage, planned at `most`, may not start, or None if it may."""
        if self.unreadable:
            return self.unreadable
        if most > self.room(stage) + MARGIN:
            return (f"up to ${most:.6f} could pass the briefing's ${CAP} cap: ${self.room(stage):.6f} is left of "
                    f"{stage}'s ${SHARES[stage]} share")
        return None

    def reused(self, step_key):
        """The ended step with these inputs, or None."""
        if self.unreadable:
            return None
        return next((step for step in reversed(self.steps) if step["key"] == step_key and step.get("cost") is not None
                     and step.get("bought") is not None), None)

    # Paying

    @contextmanager
    def step(self, stage, step_key, most, label):
        """Plan a paid step at its most, on disk before it starts, and record its cost once it ends. Raises CapReached
        without starting it if it may not start. The step's dict is yielded so the caller can note what it bought."""
        with self.lock:
            if reason := self.why_not(stage, most):
                raise CapReached(f"The briefing's {stage} was not paid for: {reason}.")
            step = {"stage": stage, "for": label, "key": step_key, "most": round(most, 9), "cost": None, "metered": {}}
            self.steps.append(step)
            self._save()
        self.current = step
        try:
            yield step
        except Exception:  # a call that failed may still have been billed
            self._end(step)
            raise
        finally:
            self.current = None
        # Not reached when the process is being stopped (a BaseException): the step then stays at its most, as a kill
        # leaves it.
        self._end(step)

    def _end(self, step):
        with self.lock:
            # Calls metered inside the step cost what they settled at; a step nobody metered keeps its most.
            step["cost"] = round(sum(step["metered"].values()), 9) if step["metered"] else step["most"]
            self._save()

    def reserve(self, model, most):
        """A metered call inside the current step, before it is sent: raise CapReached if it could pass the step's plan."""
        with self.lock:
            step = self.current
            if step is None:
                raise CapReached("A paid call outside a planned briefing step was refused.")
            used = sum(step["metered"].values())
            if used + most > step["most"] + MARGIN:
                raise CapReached(f"The briefing's {step['stage']} step planned ${step['most']:.6f}; ${used:.6f} is "
                                 f"used and the next {model} call could cost ${most:.6f}.")
            step["metered"][model] = step["metered"].get(model, 0.0) + most

    def settle(self, model, most, cost):
        """Replace a metered call's reservation with its cost. A call whose cost is never known keeps the reservation."""
        with self.lock:
            if self.current is not None:
                self.current["metered"][model] = self.current["metered"].get(model, 0.0) + cost - most

    def record(self):
        return {"format": FORMAT, "night": self.night, "cap": CAP, "shares": dict(SHARES),
                "dollars": round(self.spent(), 9), "steps": self.steps}

    def summary(self):
        """What the draft and the run's record say of the night's spend."""
        if self.unreadable:
            return {"cap": CAP, "dollars": None, "unreadable": self.unreadable}
        return {"cap": CAP, "dollars": round(self.spent(), 6),
                "by_stage": {stage: round(self.spent(stage), 6) for stage in SHARES},
                "record": f"{SPEND}/{self.night}.json"}

    def tried(self, stage, step_key, most, label, call):
        """`call(step)` made as a paid step, and again after each of WAITS while the provider fails it (PASSING): each
        try a step of its own. The last try's error stands, also when the share cannot hold another. A refusal by the
        cap, which the provider's client wraps as a lost connection, is never tried again. A call that failed all its
        tries is an outage: the later ones get one try each."""
        for wait in (*(() if self.outage else WAITS), None):
            try:
                with self.step(stage, step_key, most, label) as step:
                    return call(step)
            except PASSING as error:
                if cap_reached_inside(error):
                    raise
                if wait is None:
                    self.outage = True
                    raise
                if self.why_not(stage, most):
                    raise
            sleep(wait)

    def paid_call(self, stage, call, *, model, max_output_tokens, inputs=(), usable):
        """`call(instructions, text)` made a paid step of `stage`: reused when the same instructions and text were
        already answered tonight, else planned at the most it can cost first, and tried again when the provider fails
        it (`tried`). Only an answer `usable(answer)` accepts without a ValueError is kept for reuse, so a night run
        again asks again after an answer it could not read. A caller that needs more of its answer than that gives a
        `usable` of its own with the call."""

        def ask(instructions, text, usable=usable):
            step_key = key(stage, model, *inputs, instructions, text)
            if done := self.reused(step_key):
                return done["bought"]

            def answered(step):
                answer = call(instructions, text)
                try:
                    usable(answer)
                    step["bought"] = answer
                except ValueError:
                    pass  # paid for all the same; the stage raises when it reads it
                return answer
            return self.tried(stage, step_key, call_most(model, instructions, text, max_output_tokens), stage, answered)
        return ask


def cohere_failed(error):
    """Whether an error means Cohere failed the request: no answer in time, a lost connection or a server error."""
    return isinstance(error, httpx.TransportError) or (getattr(error, "status_code", None) or 0) >= 500


class OneAttempt:
    """Cohere's client sending each request once: its own retries would bill up to three search units on the
    reservation of one."""

    def __init__(self, client):
        self.client = client

    def rerank(self, **request):
        return self.client.rerank(**request, request_options={"max_retries": 0})

    @property
    def with_raw_response(self):
        return OneAttempt(self.client.with_raw_response)


def briefing_reranker(spend, client=None):
    """The reranker the briefing's research uses, metered against the night's record: each request is reserved at one
    search unit and settled at what Cohere says it billed: the tokens, priced by rerank_passages, when they come to
    less than that unit, else a real count of units (settle_rerank). With neither the reservation stands.

    A rerank Cohere failed (cohere_failed) is sent once more after the first of WAITS, if the question's plan holds
    another request. A search whose rerank still fails keeps its candidates in the order the hybrid search fused them
    (reported as unknown units), so a Cohere error costs that search its ranking, not the question or the night. Once a
    second try has failed too it is an outage: the night's later searches get one try each. The site's own search keeps
    its retries (daily/explanations.py)."""
    outage = False

    def rerank(query, passages, *, top_n):
        nonlocal outage
        unit, fused = usd_per_search(), (list(passages)[:top_n], None)
        for second in (False, True):
            try:
                spend.reserve(RERANK_MODEL, unit)
            except CapReached:
                if second:
                    return fused
                raise
            try:
                return request(query, passages, top_n, unit)
            except (CapReached, MissingKeyError):  # no money or no key is the night's problem, not one search's
                raise
            except Exception as error:  # a failed request may still have been billed, so its reservation stands
                if second or outage or not cohere_failed(error):
                    outage = outage or second
                    return fused
            sleep(WAITS[0])

    def request(query, passages, top_n, unit):
        charged = []
        try:
            with gateway.metering(charged):
                ranked, units = rerank_passages(query, passages, OneAttempt(client or cohere_client()), top_n=top_n)
        finally:
            for call in charged:  # on to the research run's own meter
                gateway.charge(**call)
        cost = charged[-1]["cost_usd"] if charged else None
        if cost is not None and 0 < cost < unit:
            spend.settle(RERANK_MODEL, unit, cost)
        else:
            settle_rerank(spend, RERANK_MODEL, unit, units, unit)
        return ranked, units
    return rerank


def cap_reached_inside(error):
    """The CapReached an error was raised from, or None. The OpenAI client turns a refused reservation in its request
    hook into APIConnectionError, which would otherwise end a capped night as failed, or count as a failed check
    call."""
    seen = set()
    while error is not None and id(error) not in seen:
        if isinstance(error, CapReached):
            return error
        seen.add(id(error))
        error = error.__cause__ or error.__context__
    return None
