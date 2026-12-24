"""The checks a question passes before anything is searched or sent to a model, in one fixed order.

Cheapest first: the length cap, then the visitor limit and (once it exists) the global spend cap, both checked by
the API before a run starts, then the instruction-override screen. Personal data is redacted after these, and the scope check runs alongside the first
search. Each refusal is a named outcome on the saved run, so refusals can be counted by kind. A visitor's feedback
reason passes the same checks before it reaches the investigator (`feedback_refusal`).
"""

from collections.abc import Callable
from concurrent.futures import Future, TimeoutError as Pending
from contextvars import copy_context
from dataclasses import dataclass
import logging
from threading import Thread
from time import perf_counter
from typing import Literal

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel

from scripts.daily.spend import price
from scripts.gateway import reported_cost
from scripts.security_patterns import has_instruction_override, redact_pii

from .models import ANSWER_MODEL, MAX_TOKENS
from .prompts import SCOPE_INSTRUCTIONS

# The longest benchmark question (pilot, development, validation, release and visitor; 110 questions) is 186
# characters (california-batteries) and the median 120. 1,000 characters is over five times the longest, room for
# a detailed question, and stops a padded one before it is screened, searched or sent to a model.
MAX_QUESTION_CHARS = 1000

OVER_LENGTH = (f"Please shorten your question to under {MAX_QUESTION_CHARS:,} characters and ask about the "
               "indexed sources.")
DECLINED = "Please ask a question about the indexed sources."


@dataclass(frozen=True)
class Check:
    outcome: str  # the saved run's outcome when the check refuses
    refuses: Callable[[str, str], bool]  # (the visitor's question, the whole prompt) -> refused
    answer: str  # what the visitor is told
    note: str  # the run's trace


def over_length(text: str) -> bool:
    return len(text) > MAX_QUESTION_CHARS


CHECKS = (
    # The cap counts the visitor's words only, so a retry's added hint cannot push a question over it.
    Check("over_length", lambda question, prompt: over_length(question), OVER_LENGTH,
          "Question over the length cap."),
    # The visitor limit and the global spend cap come here in the order, but they are the API's (`admit` in
    # api/app.py): only it knows the visitor, and a capped question gets the capped reply, not a run.
    # The screen reads the whole prompt, hint included, as it did before the cap.
    Check("security_decline", lambda question, prompt: has_instruction_override(prompt), DECLINED,
          "Question declined."),
)

# Outcomes of a refused question: such a run has nothing to review or investigate. All but out_of_scope are
# refused before any model call.
REFUSED_OUTCOMES = frozenset({*(check.outcome for check in CHECKS), "out_of_scope"})
# Outcomes with no answer to review, save or investigate: the refusals, and a clarifying question (needs_detail),
# which is not a refusal and is counted apart from them.
UNANSWERED_OUTCOMES = REFUSED_OUTCOMES | {"needs_detail"}


def refusal(question: str, prompt: str) -> Check | None:
    """The first check, in order, that refuses the question; None when it passes them all."""
    return next((check for check in CHECKS if check.refuses(question, prompt)), None)


# A visitor's feedback reason is sent to the investigator, so it passes the same checks in the same order and is
# redacted the same way (see triggers.feedback). Only what the visitor is told differs.
FEEDBACK_ANSWERS = {
    "over_length": f"Please shorten your feedback to under {MAX_QUESTION_CHARS:,} characters.",
    "security_decline": "Please describe what was wrong with the answer.",
}


def feedback_refusal(reason: str) -> dict | None:
    """The declined outcome and its message when a feedback reason fails a check; None when it passes them all."""
    # A reason has no added hint, so it is both the visitor's words and the whole prompt.
    check = refusal(reason, reason)
    if check is None:
        return None
    # A check added later without feedback wording falls back to the question's message.
    return {"outcome": check.outcome, "answer": FEEDBACK_ANSWERS.get(check.outcome, check.answer)}


def saved_question(question: str) -> str:
    """The question as a run saves it: redacted, then cut to the cap so a padded question is not stored whole."""
    question = redact_pii(question)
    return question[:MAX_QUESTION_CHARS] + "…" if over_length(question) else question


# The scope check: one call to the default model, started with the run so it overlaps the first decision and
# search, and read once the first search is done. Out of scope ends the run there. A check that fails or is not
# back in time lets the run go on: the answer is still only claims with verified quotes from the archive.
OUT_OF_SCOPE = ("Sorry, that request is outside what this assistant does: it answers questions from published "
                "energy and economic sources.")
# How long the run waits for the verdict once its first search is done (by then the check has usually answered).
SCOPE_WAIT_SECONDS = 10
# What the run is charged for a check it stopped waiting for: the most it can cost, a token for each byte of its longest
# request (the question and a reply to a clarifying question at their length caps) and every token the model may write.
UNREAD_CHECK_USD = price(ANSWER_MODEL, 12_000, MAX_TOKENS)

logger = logging.getLogger(__name__)


# A question whose answer depends on a detail the visitor did not give ends with one fixed clarifying question per
# kind of detail, never model text, so nothing unverified reaches the page. Place only for now: the agent is told
# today's date, which fixes the period ("this winter"). A run is asked at most once (see run_question's `detail`).
CLARIFYING_QUESTIONS = {
    "place": "Which country or region do you mean? The archive covers mainly the US, the UK and Germany.",
}
VERDICTS = ("in_scope", "out_of_scope", "needs_detail")


class ScopeVerdict(BaseModel):
    verdict: Literal["in_scope", "out_of_scope", "needs_detail"]
    # The missing detail of a needs_detail verdict; None otherwise.
    detail: Literal["place"] | None


def check_scope(question: str, model) -> dict:
    """Ask the model whether the (screened) question is in scope: the verdict and the call's reported tokens."""
    structured = model.with_structured_output(ScopeVerdict, method="json_schema", strict=True, include_raw=True)
    reply = structured.invoke([SystemMessage(content=SCOPE_INSTRUCTIONS), HumanMessage(content=question)])
    if reply["parsed"] is None:
        raise ValueError("The scope check returned no verdict.")
    usage = reply["raw"].usage_metadata or {}
    verdict = reply["parsed"]
    detail = {"detail": verdict.detail} if verdict.verdict == "needs_detail" else {}
    return {"verdict": verdict.verdict, **detail, "input_tokens": usage.get("input_tokens"),
            "output_tokens": usage.get("output_tokens"),
            "cost_usd": reported_cost(reply["raw"].response_metadata.get("headers"))}


def start_scope_check(check: Callable[[str], dict], question: str) -> Future:
    """Run check(question) on its own thread; the run carries on and reads the verdict later.

    A daemon thread, so a check still waiting on the provider when the run is over never holds up the process's
    exit (a ThreadPoolExecutor's worker is joined at exit). It runs in the caller's context, so a call that is never
    answered is charged to the run, and the run's tracing setting holds for the check too.
    """
    pending = Future()

    def timed():
        started = perf_counter()
        try:
            result = check(question)
        except Exception as error:  # noqa: BLE001 - handed to the run, which records it
            pending.set_exception(error)
        else:
            pending.set_result({**result, "seconds": round(perf_counter() - started, 3)})

    Thread(target=copy_context().run, args=(timed,), name="scope-check", daemon=True).start()
    return pending


def scope_verdict(pending: Future, wait: float) -> dict:
    """The check's result for the saved run; a failure or a late answer is recorded and counts as in scope."""
    try:
        result = pending.result(timeout=wait)
    except Pending:
        return {"verdict": "timed_out"}
    except Exception as error:  # noqa: BLE001 - any failure of the check lets the run go on
        logger.warning("Scope check failed (%s); the run goes on", type(error).__name__)
        return {"verdict": "failed", "error": type(error).__name__}
    if result.get("verdict") not in VERDICTS:
        return {"verdict": "failed", "error": "unknown verdict"}
    if result["verdict"] == "needs_detail" and result.get("detail") not in CLARIFYING_QUESTIONS:
        # A missing detail with no fixed question cannot be asked; the run answers the question as it is.
        return {**result, "verdict": "in_scope", "unknown_detail": result.get("detail")}
    return result


def settle_scope_check(run, pending: Future, wait: float) -> dict:
    """Read the verdict into the run, and count the check's call in the run's model calls and token totals."""
    run.scope_check = scope_verdict(pending, wait)
    cost = UNREAD_CHECK_USD if run.scope_check["verdict"] == "timed_out" else run.scope_check.get("cost_usd")
    run.usage.add_call(ANSWER_MODEL, run.scope_check.get("seconds"), run.scope_check.get("input_tokens"),
                       run.scope_check.get("output_tokens"), cost)
    return run.scope_check
