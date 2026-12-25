"""Ingestion's own daily spend cap, separate from the visitors' cap.

The daily run makes paid calls for report searches, embeddings of new or changed passages and summaries of new EIA news
documents. Each is priced by token count or rerank unit before it is sent: a call that would take the day's spend past the
cap is not sent, and the run stops as capped. The day's spend is what this run has spent plus what earlier runs
recorded for the same day in data/daily-runs/.

Embeddings are counted with tiktoken, as Chroma sends the texts as they are. A summary is checked against the most it
could cost (its input plus max_output_tokens) and charged what the provider reports, or that most if it reports
nothing or the call fails. Its input is counted with the embedding model's tokenizer, an estimate; the provider's own
count is what is charged. The run's summary client does not retry, so one call is one charge; Chroma's embedder may
retry a batch it was charged for once. Each of these can pass the cap by at most a call, which at about $0.005 a day is
far below it.

A run's record is saved after each step, so a run killed in the middle of one would lose what that step sent. Each paid
call is therefore also written to the run's journal (data/daily-runs/<version>.spend.jsonl) before it is sent, at the
most it can cost, and a run that never ended counts the larger of its record and its journal.

This is a stopgap for the self-hosted gateway (docs/gateway.md). Embeddings already go through it when RAG_GATEWAY_URL is
set; once summaries do too and an ingestion key carries this cap as its daily budget, let the gateway refuse them and
retire this module.
"""

from dataclasses import dataclass, field
import json
import math
import os
from pathlib import Path

# Dollars per 1M tokens, (input, output), from OpenAI's price list; check them against the bills. A model missing
# here is refused rather than counted as free.
PRICES = {
    "text-embedding-3-small": (0.02, 0.0),
    "gpt-6-luna": (0.10, 0.50),
}


class CapReached(Exception):
    """The next paid call would take the day's ingestion spend past the cap."""


def price(model, input_tokens, output_tokens=0):
    if model not in PRICES:
        raise ValueError(f"No price for {model} in scripts/daily/spend.py PRICES; add it before the daily run uses it.")
    per_input, per_output = PRICES[model]
    return (input_tokens * per_input + output_tokens * per_output) / 1e6


def settle_rerank(spend, model, reserved, units, unit_price):
    """Replace a rerank's reservation with what Cohere says it billed: only a finite count of at least one search unit.
    A search that was sent was billed, so anything less, or no count (a reranker billed by the token reports none), is
    not its cost, and the reservation stands."""
    if isinstance(units, (int, float)) and math.isfinite(units) and units >= 1:
        spend.settle(model, reserved, units * unit_price)


def parse_cap(value):
    """The cap in dollars from the setting's text: a finite amount above zero, else ValueError."""
    try:
        cap = float(value)
    except ValueError:
        cap = math.nan
    if not math.isfinite(cap) or cap <= 0:
        raise ValueError(repr(value))
    return cap


def spent_on(records, day):
    """What the runs of this day spent, in dollars: what each recorded, or for a run that never ended (killed), the
    larger of that and what its journal set aside before each call.

    A record that cannot be read (a run killed while writing it) counts by its journal alone.
    """
    records, day = Path(records), day.isoformat()
    journals = {path.name.removesuffix(JOURNAL): _journal(path, day)
                for path in (records.glob(f"*{JOURNAL}") if records.is_dir() else ())}
    total = 0.0
    for path in records.glob("*.json") if records.is_dir() else ():
        try:
            record = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(record, dict) and record.get("day") == day:
            recorded = record.get("spend", {}).get("dollars", 0)
            journal = journals.pop(path.stem, 0.0)
            total += recorded if record.get("ended_at") else max(recorded, journal)
    return total + sum(journals.values())


JOURNAL = ".spend.jsonl"


def _journal(path, day):
    """The dollars a run's journal set aside on this day. A line cut short by a kill is the call that was not sent."""
    total = 0.0
    try:
        lines = path.read_text().splitlines()
    except OSError:
        return total
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and entry.get("day") == day:
            total += entry.get("dollars", 0)
    return total


@dataclass
class Budget:
    cap: float
    spent_earlier_today: float = 0.0
    by_model: dict = field(default_factory=dict)
    # Where each call is written before it is sent, and the day it counts for (spent_on).
    journal: Path | None = None
    day: str | None = None

    @property
    def spent(self):
        return sum(usage["dollars"] for usage in self.by_model.values())

    def check(self, model, input_tokens, output_tokens=0):
        """Raise CapReached unless a call of this size fits under the cap; if it does, write it to the journal, as it is
        about to be sent."""
        cost = price(model, input_tokens, output_tokens)
        self._check_cost(model, cost)
        self._set_aside(model, cost)

    def reserve_search(self, model, cost):
        """Reserve one rerank unit before dispatch, including a call whose response is lost."""
        self._check_cost(model, cost)
        self._set_aside(model, cost)
        usage = self.by_model.setdefault(model, {"calls": 0, "dollars": 0.0})
        usage["calls"] += 1
        usage["dollars"] += cost

    def _check_cost(self, model, cost):
        if self.spent_earlier_today + self.spent + cost > self.cap:
            raise CapReached(f"Ingestion's daily spend cap of ${self.cap} would be passed: ${self.spent_earlier_today:.6f} "
                             f"spent by earlier runs today, ${self.spent:.6f} by this run, ${cost:.6f} for the next "
                             f"{model} call. No paid call was sent past it.")

    def _set_aside(self, model, cost):
        """On disk before the call goes out, so a kill straight after it does not lose it."""
        if self.journal is None:
            return
        with open(self.journal, "a", encoding="utf-8") as journal:
            journal.write(json.dumps({"day": self.day, "model": model, "dollars": cost}) + "\n")
            journal.flush()
            os.fsync(journal.fileno())

    def charge(self, model, input_tokens, output_tokens=0):
        usage = self.by_model.setdefault(model, {"calls": 0, "input_tokens": 0, "output_tokens": 0, "dollars": 0.0})
        usage["calls"] += 1
        usage["input_tokens"] += input_tokens
        usage["output_tokens"] += output_tokens
        usage["dollars"] = price(model, usage["input_tokens"], usage["output_tokens"])

    def record(self):
        return {"cap": self.cap, "spent_earlier_today": self.spent_earlier_today, "dollars": self.spent,
                "by_model": self.by_model}


class MeteredEmbeddings:
    """Checks and charges each batch of passage texts before Chroma embeds it (`index_passages`' before_embedding)."""

    def __init__(self, budget, model, encoding):
        self.budget, self.model, self.encoding = budget, model, encoding

    def __call__(self, texts):
        tokens = sum(len(self.encoding.encode_ordinary(text)) for text in texts)
        self.budget.check(self.model, tokens)
        self.budget.charge(self.model, tokens)  # charged before sending: a failed call may still be billed


class MeteredResponses:
    """Wraps an OpenAI client's responses.create: checked against the budget before, charged after."""

    def __init__(self, client, budget, encoding):
        self.client, self.budget, self.encoding = client, budget, encoding
        self.responses = self

    def create(self, *, model, instructions, input, max_output_tokens, **kwargs):
        estimate = len(self.encoding.encode_ordinary(instructions)) + len(self.encoding.encode_ordinary(input))
        self.budget.check(model, estimate, max_output_tokens)
        try:
            response = self.client.responses.create(model=model, instructions=instructions, input=input,
                                                    max_output_tokens=max_output_tokens, **kwargs)
        except Exception:
            self.budget.charge(model, estimate, max_output_tokens)  # a call that failed may still have been billed
            raise
        usage = getattr(response, "usage", None)
        reported_in, reported_out = getattr(usage, "input_tokens", None), getattr(usage, "output_tokens", None)
        self.budget.charge(model, estimate if reported_in is None else reported_in,
                           max_output_tokens if reported_out is None else reported_out)
        return response
