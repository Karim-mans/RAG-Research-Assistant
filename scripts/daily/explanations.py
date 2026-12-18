"""Prepare the explanations the Latest changes cards open: the nightly step between the Explorer files and the switch.

For the newest edition's largest changes (the first MAX_EXPLANATIONS cards) it runs the investigation a visitor's
Investigate button would: the same prepared question, checked figures and cutoff, answered from tonight's public index
and kept in the API's run store as an ordinary shared answer. A change already explained with the same inputs is reused
(api/investigations.py), so most nights run nothing. Each answer is linked to the card whose exact month and cells it
explains, never to the year's figures alone.

The spend is capped per edition, apart from ingestion's daily cap. EditionSpend keeps each edition's total in its own
file, written before every paid call with the most that call could cost and corrected once its cost is known. So a
night run again, a failed step or a killed run starts from what was already spent. A call that could pass the cap is
not sent.
"""

from contextlib import closing
import json
import os
import sqlite3
from threading import Lock
from uuid import uuid4

import openai
import tiktoken

from api.answer import answer_view, shared_view
from api.investigations import current_inputs, keep_explanation, run_options, saved_explanation
from api.served_forecasts import Outdated, ServedForecasts
from api.store import RunStore
from scripts.daily.spend import CapReached, price
from scripts.forecasts.cards import investigation_key, link_explanations
from scripts.forecasts.investigation import Change, NotInvestigable, prepare
from scripts.gateway import openai_endpoint, reported_cost
from scripts.indexing.embeddings import MODEL
from scripts.rag_assistant.research_agent.utils.run_figures import call_cost
from scripts.retrieval.rerank import RERANK_MODEL, rerank_passages, usd_per_search

MAX_EXPLANATIONS = 5


def spend_path(archive, edition):
    return archive.parent / "explanation-spend" / f"{edition}.json"


class EditionSpend:
    """What explaining one edition's changes has cost, in dollars, against the edition's cap."""

    def __init__(self, path, cap):
        self.path, self.cap = path, cap
        # A file that cannot be read raises: unknown spend must not read as none.
        self.earlier = json.loads(path.read_text())["dollars"] if path.exists() else 0.0
        self.by_model = {}
        self.capped = False
        self.lock = Lock()  # the scope check calls the model on its own thread

    @property
    def spent(self):
        return sum(self.by_model.values())

    def reserve(self, model, most):
        """Count the most a call could cost, before it is sent; raise CapReached if that could pass the cap."""
        with self.lock:
            if self.earlier + self.spent + most > self.cap + 1e-9:  # the margin is for float sums, not for spending
                self.capped = True
                raise CapReached(f"This edition's explanations could pass their ${self.cap} cap: "
                                 f"${self.earlier + self.spent:.6f} spent, up to ${most:.6f} for the next {model} call.")
            self._add(model, most)

    def settle(self, model, most, cost):
        """Replace a call's reservation with its cost. A call whose cost is never known keeps the reservation."""
        with self.lock:
            self._add(model, cost - most)

    def _add(self, model, dollars):
        self.by_model[model] = self.by_model.get(model, 0.0) + dollars
        self.path.parent.mkdir(parents=True, exist_ok=True)
        partial = self.path.with_suffix(".partial")
        partial.write_text(json.dumps({"dollars": self.earlier + self.spent}))
        partial.replace(self.path)


def metered_client(spend, transport=None):
    """An OpenAI client for the run's answer and scope-check calls, each reserved before it is sent. It does not
    retry: a retried call could be billed twice and counted once."""
    encoding = tiktoken.encoding_for_model(MODEL)  # an estimate for the answer model; its own count is what is charged

    def reserve(request):
        body = json.loads(request.content)
        tokens = len(encoding.encode_ordinary(request.content.decode()))
        most = price(body["model"], tokens, body["max_output_tokens"])
        spend.reserve(body["model"], most)
        request.extensions["reserved"] = (body["model"], most)

    def settle(response):
        if response.status_code != 200:
            return
        model, most = response.request.extensions["reserved"]
        usage = json.loads(response.read()).get("usage") or {}
        cost = call_cost({"model": model, "cost_usd": reported_cost(response.headers),
                          "input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens"),
                          "cached_tokens": (usage.get("input_tokens_details") or {}).get("cached_tokens")})
        if cost is not None:
            spend.settle(model, most, cost)

    base_url, key_setting = openai_endpoint()
    http = openai.DefaultHttpxClient(transport=transport, event_hooks={"request": [reserve], "response": [settle]})
    return openai.OpenAI(api_key=os.environ[key_setting], base_url=base_url, max_retries=0, http_client=http)


def metered_reranker(spend):
    def rerank(*args, **kwargs):
        unit = usd_per_search()
        spend.reserve(RERANK_MODEL, unit)
        ranked, units = rerank_passages(*args, **kwargs)
        if units is not None:
            spend.settle(RERANK_MODEL, unit, units * unit)
        return ranked, units
    return rerank


class MeteredCollection:
    """The public collection, its query embeddings reserved before they are sent."""

    def __init__(self, collection, spend):
        self.collection, self.spend = collection, spend
        self.encoding = tiktoken.encoding_for_model(MODEL)

    def __getattr__(self, name):
        return getattr(self.collection, name)

    def query(self, **inputs):
        tokens = sum(len(self.encoding.encode_ordinary(text)) for text in inputs.get("query_texts") or ())
        if tokens:
            self.spend.reserve(MODEL, price(MODEL, tokens))
        return self.collection.query(**inputs)


def prepare_explanations(folder, archive, index, run_store, cap, *, answer, open_collection):
    """Explain the staged cards' largest changes and link the answers. Returns (detail for the record, problem or
    None). Reaching the cap is a problem only on the night it happens, so the rest of the month brings no alerts."""
    payload = json.loads((folder / "cards.json").read_text(encoding="utf-8"))
    shown = [card for card in payload["cards"] if card["investigation"]][:MAX_EXPLANATIONS]
    if not shown:
        return {"cards": [], "dollars": 0}, None
    edition = payload["newest_edition"]
    spend = EditionSpend(spend_path(archive, edition), cap)
    preparing = Preparing(folder, archive, index, RunStore(run_store), spend, answer, open_collection)
    linked, results = {}, []
    for card in shown:
        before = spend.spent
        result = {"card": card["headline"], "target_period": card["investigation"]["target_period"]}
        try:
            result["outcome"], ask_id = preparing.explain(card["investigation"])
            if ask_id:
                linked[investigation_key(card["investigation"])] = result["answer"] = ask_id
        except (NotInvestigable, Outdated) as error:
            result.update(outcome="not investigable", reason=str(error))
        except Exception as error:  # one failure costs that card its explanation, nothing else
            result.update(outcome="failed", reason=f"{type(error).__name__}: {error}")
        result["dollars"] = round(spend.spent - before, 6)
        results.append(result)
    if linked:
        link_explanations(folder, linked)
    detail = {"edition": edition, "cards": results, "dollars": round(spend.spent, 6), "cap": cap,
              "spent_earlier": round(spend.earlier, 6), "by_model": spend.by_model}
    problems = [f"{r['card']}: {r['reason']}" for r in results if r["outcome"] == "failed"]
    if spend.capped and spend.spent:
        problems.append(f"the ${cap} cap for the {edition} edition was reached")
    return detail, "Explanations not prepared: " + "; ".join(problems) if problems else None


class Preparing:
    """One night's investigations: what they read, answer with and spend."""

    def __init__(self, folder, archive, index, store, spend, answer, open_collection):
        self.archive, self.index, self.store, self.spend = archive, index, store, spend
        self.staged = ServedForecasts(folder)
        self.answer, self.open_collection = answer, open_collection
        self.paid = None  # the metered clients, opened for the first change that needs a run

    def explain(self, shown):
        """(outcome, ask ID to link or None) for one card's investigation."""
        change = Change(*(shown[k] for k in ("series_id", "target_period", "kind", "from_edition", "to_edition")))
        with closing(sqlite3.connect(self.archive.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            investigation = prepare(db, change)
        self.staged.check(investigation)  # the same cells and release dates as the cards being staged
        inputs = current_inputs(investigation)
        outcome, ask_id = "reused", saved_explanation(self.store, self.index, inputs)
        if ask_id is None:
            if self.spend.capped:
                return "cap reached", None
            outcome, ask_id = self.run(investigation, inputs)
        # Only a cited answer can be opened from a card; a saved refusal still answers the Investigate button.
        return outcome, ask_id if ask_id and shared_view(self.store.get(ask_id)) else None

    def run(self, investigation, inputs):
        if self.paid is None:
            self.paid = {"collection": MeteredCollection(self.open_collection(), self.spend),
                         "client": metered_client(self.spend), "reranker": metered_reranker(self.spend)}
        ask_id = str(uuid4())
        self.store.start(ask_id, investigation.question)
        try:
            saved = self.answer(investigation.question, index=self.index, **self.paid, **run_options(investigation))
            if self.spend.capped:
                # The assistant may return an earlier draft when a later call is refused. Keeping it would offer a
                # cut-short answer for good.
                raise CapReached("The cap stopped this investigation before it finished.")
        except Exception as error:
            self.store.fail(ask_id, f"{type(error).__name__}: {error}", getattr(error, "run_id", None))
            if self.spend.capped:
                return "cap reached", None
            raise
        keep_explanation(self.store, self.index, ask_id, saved, inputs)
        self.store.finish(ask_id, saved)
        kind = answer_view(saved)["kind"]
        return "prepared" if kind == "answer" else kind, ask_id
