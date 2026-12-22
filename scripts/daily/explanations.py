"""Prepare the explanations the Latest changes cards open: the nightly step between the Explorer files and the switch.

For the newest edition's largest changes (the first MAX_EXPLANATIONS cards the page shows) it runs the investigation
a visitor's Investigate button would: the same prepared question, checked figures and cutoff, answered from tonight's
public index and kept in the API's run store as an ordinary shared answer. A change already explained with the same
inputs is reused (api/investigations.py), so most nights run nothing. Each answer is linked to the card whose exact
month and cells it explains, never to the year's figures alone.

The spend is capped per edition, apart from ingestion's daily cap. EditionSpend keeps each edition's total in its own
file, written before every paid call with the most that call could cost and corrected once its cost is known. So a
night run again, a failed step or a killed run starts from what was already spent. A call that could pass the cap is
not sent, and once one was refused nothing more is tried for that edition. The most a call could cost counts one input
token for every byte it sends (a byte-level tokenizer never makes more) and every attempt its client may make: the
model client makes one, while Cohere's and Chroma's embedder retry twice. The file also keeps which changes were paid
for, so an edition pays for at most MAX_EXPLANATIONS changes over all its nights, how often each change failed, so a
hopeless one is not bought every night, and whether a run was killed here: the server is short of memory, and trying
again could keep every later index from being served.

A draft the assistant returned because a later call failed (CUT_SHORT) is not what the inputs would give: it is
stored as failed, never linked or listed, and tried again on a later night like any other failure.
"""

from contextlib import closing
import json
import os
import sqlite3
from threading import Lock
from uuid import uuid4

import openai

from api.answer import answer_view, listable
from api.investigations import current_inputs, keep_explanation, run_options, saved_explanation
from api.served_forecasts import Outdated, ServedForecasts
from api.store import RunStore
from scripts.daily.spend import CapReached, price
from scripts.forecasts.cards import investigation_key, link_explanations, one_per_place
from scripts.forecasts.investigation import Change, NotInvestigable, prepare
from scripts.gateway import openai_endpoint, reported_cost
from scripts.indexing.embeddings import MODEL
from scripts.rag_assistant.research_agent.utils.nodes import CUT_SHORT
from scripts.rag_assistant.research_agent.utils.run_figures import call_cost
from scripts.retrieval.rerank import RERANK_MODEL, rerank_passages, usd_per_search
from scripts.sources.permissions import TakenOff

MAX_EXPLANATIONS = 5  # changes an edition pays to explain, over all its nights
# Requests a paid call may send: Cohere's client and Chroma's OpenAI embedder each retry a failed one twice.
ATTEMPTS = 3
PAUSED = "paused: EIA's reports are withheld while one of its data series is off"
MAX_FAILURES = 3  # nights a change that gives no usable answer is tried with the same inputs


def own_question(question):
    """The scope check of a prepared question: the site wrote it from its own template, so no model need judge it."""
    return {"verdict": "in_scope", "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}


def spend_path(archive, edition):
    return archive.parent / "explanation-spend" / f"{edition}.json"


class EditionSpend:
    """What explaining one edition's changes has cost, in dollars, against the edition's cap. `stopped` says why no
    more may be spent on the edition, or None."""

    def __init__(self, path, cap):
        self.path, self.cap = path, cap
        self.by_model = {}
        self.lock = Lock()  # a run's calls may come from more than one thread
        self.capped = self.stopped = self.unreadable = None
        self.earlier, self.failures, self.explained, self.running = 0.0, {}, [], False
        if not path.exists():
            return
        try:
            saved = json.loads(path.read_text())
            self.earlier, self.failures = float(saved["dollars"]), saved.get("failures", {})
            self.explained = list(saved.get("explained", []))
        except (OSError, ValueError, KeyError, TypeError) as error:  # unknown spend must not read as none
            self.stopped, self.unreadable = "spend unknown", f"{path} cannot be read: {type(error).__name__}"
            return
        self.capped = bool(saved.get("capped"))
        self.running = bool(saved.get("running"))
        self.stopped = ("an earlier run was killed" if self.running else "cap reached" if self.capped else None)

    @property
    def spent(self):
        return sum(self.by_model.values())

    def reserve(self, model, most):
        """Count the most a call could cost, before it is sent; raise CapReached if that could pass the cap."""
        with self.lock:
            if self.earlier + self.spent + most > self.cap + 1e-9:  # the margin is for float sums, not for spending
                self.capped, self.stopped = True, "cap reached"
                self._save()
                raise CapReached(f"This edition's explanations could pass their ${self.cap} cap: "
                                 f"${self.earlier + self.spent:.6f} spent, up to ${most:.6f} for the next {model} call.")
            self._add(model, most)

    def settle(self, model, most, cost):
        """Replace a call's reservation with its cost. A call whose cost is never known keeps the reservation."""
        with self.lock:
            self._add(model, cost - most)

    def _add(self, model, dollars):
        self.by_model[model] = self.by_model.get(model, 0.0) + dollars
        self._save()

    def mark_running(self, running):
        """Note that paid work has begun, or ended; a killed run leaves it begun."""
        with self.lock:
            self.running = running
            self._save()

    def may_explain(self, change):
        """Whether this change may be paid for: it was before, or the edition has paid for fewer than the most."""
        return change in self.explained or len(self.explained) < MAX_EXPLANATIONS

    def note_explained(self, change):
        """Record, before its first paid call, that this change is being paid for."""
        with self.lock:
            if change not in self.explained:
                self.explained.append(change)
                self._save()

    def count_failure(self, key):
        with self.lock:
            self.failures[key] = self.failures.get(key, 0) + 1
            self._save()

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        partial = self.path.with_suffix(".partial")
        partial.write_text(json.dumps({"dollars": self.earlier + self.spent, "capped": bool(self.capped),
                                       "running": self.running, "failures": self.failures,
                                       "explained": self.explained}))
        partial.replace(self.path)


def metered_client(spend, transport=None, seen=None, timeout=None):
    """An OpenAI client for the run's model calls, each reserved before it is sent. It does not retry, and the hook
    sees every request it sends, so each one sent is reserved. The input is counted as one token per byte of the
    request, which no byte-level tokenizer exceeds; the provider's own count is what is charged. `seen(model)`, when
    given, is told the model each answered reply reports (the briefing's test records the version that answered).
    `timeout` (seconds) replaces the client's ten-minute default; the briefing passes a shorter one. A call that times
    out is never settled, so it keeps its reservation."""

    def reserve(request):
        body = json.loads(request.content)
        most = price(body["model"], len(request.content), body["max_output_tokens"])
        spend.reserve(body["model"], most)
        request.extensions["reserved"] = (body["model"], most)

    def settle(response):
        if response.status_code != 200:
            return
        model, most = response.request.extensions["reserved"]
        body = json.loads(response.read())
        if seen is not None:
            seen(body.get("model"))
        usage = body.get("usage") or {}
        cost = call_cost({"model": model, "cost_usd": reported_cost(response.headers),
                          "input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"),
                          "cached_tokens": (usage.get("input_tokens_details") or {}).get("cached_tokens")})
        if cost is not None:
            spend.settle(model, most, cost)

    base_url, key_setting = openai_endpoint()
    http = openai.DefaultHttpxClient(transport=transport, event_hooks={"request": [reserve], "response": [settle]})
    timeout_arg = {"timeout": timeout} if timeout is not None else {}  # the site's own explanations keep the default
    return openai.OpenAI(api_key=os.environ[key_setting], base_url=base_url, max_retries=0, http_client=http,
                         **timeout_arg)


def metered_reranker(spend):
    def rerank(*args, **kwargs):
        unit = usd_per_search()
        most = ATTEMPTS * unit  # one search unit for each request Cohere's client may send
        spend.reserve(RERANK_MODEL, most)
        ranked, units = rerank_passages(*args, **kwargs)
        if units is not None:
            spend.settle(RERANK_MODEL, most, units * unit)
        return ranked, units
    return rerank


class MeteredCollection:
    """The public collection, its query embeddings reserved before they are sent: a token per byte, for every attempt
    the embedder may make. Their cost is never reported here, so the reservation stands."""

    def __init__(self, collection, spend):
        self.collection, self.spend = collection, spend

    def __getattr__(self, name):
        return getattr(self.collection, name)

    def query(self, **inputs):
        tokens = sum(len(text.encode()) for text in inputs.get("query_texts") or ())
        if tokens:
            self.spend.reserve(MODEL, ATTEMPTS * price(MODEL, tokens))
        return self.collection.query(**inputs)


def prepare_explanations(folder, archive, index, run_store, cap, *, answer, open_collection, withheld=frozenset):
    """Explain the staged cards' largest changes and link the answers. While any publisher's text is
    withheld (`withheld()`), saved answers are still linked, for when it is back, but none is prepared or paid for.
    Returns (detail for the record, problem or None). Reaching the cap is a problem only on the night it
    happens, so the rest of the month brings no alerts."""
    payload = json.loads((folder / "cards.json").read_text(encoding="utf-8"))
    # The cards as the page will show them, so that none is paid for that a larger move takes the place of.
    cards = [card for card in one_per_place(payload["cards"]) if card["investigation"]][:MAX_EXPLANATIONS]
    if not cards:
        return {"cards": [], "dollars": 0}, None
    edition = payload["newest_edition"]
    spend = EditionSpend(spend_path(archive, edition), cap)
    capped_before = spend.capped
    explainer = Explainer(folder, archive, index, RunStore(run_store), spend, answer, open_collection, withheld)
    results = [explainer.result(card) for card in cards]
    explainer.close()
    problems = [f"{r['card']}: {r['reason']}" for r in results if r["outcome"] == "failed"]
    if spend.unreadable:
        problems.append(spend.unreadable)
    if spend.capped and not capped_before:
        problems.append(f"the ${cap} cap for the {edition} edition was reached")
    try:
        link_explanations(folder, {investigation_key(card["investigation"]): r["answer"]
                                   for card, r in zip(cards, results) if "answer" in r})
    except OSError as error:  # the costs are still recorded, and the next night links the saved answers
        problems.append(f"the cards could not be linked: {error}")
    detail = {"edition": edition, "cards": results, "dollars": round(spend.spent, 6), "cap": cap,
              "spent_earlier": None if spend.unreadable else round(spend.earlier, 6), "by_model": spend.by_model}
    return detail, "Explanations not prepared: " + "; ".join(problems) if problems else None


class Explainer:
    """Explains one night's cards: what the investigations read, answer with and spend."""

    def __init__(self, folder, archive, index, store, spend, answer, open_collection, withheld=frozenset):
        self.archive, self.index, self.store, self.spend = archive, index, store, spend
        self.staged = ServedForecasts(lambda: folder)
        self.answer, self.open_collection, self.withheld = answer, open_collection, withheld
        self.metered = None  # the clients that pay, opened for the first change that needs a run

    def result(self, card):
        """One card's line in the run record: its outcome, cost and, when a card can open it, the answer's ID."""
        before = self.spend.spent
        result = {"card": card["headline"], "target_period": card["investigation"]["target_period"]}
        try:
            result["outcome"], ask_id = self.explain(card["investigation"])
            if ask_id and listable(self.store.get(ask_id)):  # a refusal is kept for the button but not linked
                result["answer"] = ask_id
        except (NotInvestigable, Outdated) as error:
            result.update(outcome="not investigable", reason=str(error))
        except Exception as error:  # one failure costs that card its explanation, nothing else
            result.update(outcome="failed", reason=f"{type(error).__name__}: {error}")
        return {**result, "dollars": round(self.spend.spent - before, 6)}

    def explain(self, requested):
        """(outcome, ask ID or None) for the investigation a card offers: the saved answer, else a new run."""
        change = Change(*(requested[k] for k in ("series_id", "target_period", "kind", "from_edition", "to_edition")))
        with closing(sqlite3.connect(self.archive.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            investigation = prepare(db, change)
        self.staged.check(investigation)  # the same cells and release dates as the cards being staged
        inputs = current_inputs(investigation)
        if ask_id := saved_explanation(self.store, self.index, inputs):
            return "reused", ask_id
        if self.withheld():
            return PAUSED, None
        if self.spend.stopped:
            return self.spend.stopped, None
        key = "|".join(inputs.row())
        if self.spend.failures.get(key, 0) >= MAX_FAILURES:
            return "given up", None
        change = investigation_key(requested)
        if not self.spend.may_explain(change):
            return "limit reached", None
        self.spend.note_explained(change)
        try:
            outcome, ask_id = self.run(investigation, inputs)
        except TakenOff:  # the switch stopped it, so it is no failure of this change
            return PAUSED, None
        except Exception:
            if self.spend.capped:
                return self.spend.stopped, None
            self.spend.count_failure(key)
            raise
        if not saved_explanation(self.store, self.index, inputs):  # a citation failure, or a draft cut short
            self.spend.count_failure(key)
        return outcome, ask_id

    def run(self, investigation, inputs):
        if self.metered is None:
            self.spend.mark_running(True)  # before the index is loaded, which takes the most memory
            self.metered = {"collection": MeteredCollection(self.open_collection(), self.spend),
                            "client": metered_client(self.spend), "reranker": metered_reranker(self.spend)}
        ask_id = str(uuid4())
        self.store.start(ask_id, investigation.question)
        try:
            saved = self.answer(investigation.question, index=self.index, scope_check=own_question,
                                withheld=self.withheld, **self.metered,
                                **run_options(investigation))
            if self.spend.capped:
                # The assistant may return an earlier draft when a later call is refused. Keeping it would offer a
                # cut-short answer for good.
                raise CapReached("The cap stopped this investigation before it finished.")
        except Exception as error:
            self.store.fail(ask_id, f"{type(error).__name__}: {error}", getattr(error, "run_id", None))
            raise
        if CUT_SHORT in (saved.trace or ()):
            # An earlier draft, returned because a later call failed: neither linked, listed nor kept for reuse.
            self.store.fail(ask_id, "A later call failed, so only an earlier draft was returned.", saved.run_id)
            return "cut short", None
        keep_explanation(self.store, self.index, ask_id, saved, inputs)
        self.store.finish(ask_id, saved)
        kind = answer_view(saved)["kind"]
        return "prepared" if kind == "answer" else kind, ask_id

    def close(self):
        """The paid work ended without being killed."""
        if self.spend.running and self.spend.stopped != "an earlier run was killed":
            self.spend.mark_running(False)
