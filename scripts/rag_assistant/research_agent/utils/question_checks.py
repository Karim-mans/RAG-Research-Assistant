"""The checks a question passes before anything is searched or sent to a model, in one fixed order.

Cheapest first: the length cap, then (once they exist) the visitor limit and the global spend cap, then the
instruction-override screen. Personal data is redacted after these, and the scope check runs alongside the first
search. Each refusal is a named outcome on the saved run, so refusals can be counted by kind.
"""

from collections.abc import Callable
from dataclasses import dataclass

from scripts.security_patterns import has_instruction_override, redact_pii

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


CHECKS = (
    # The cap counts the visitor's words only, so a retry's added hint cannot push a question over it.
    Check("over_length", lambda question, prompt: len(question) > MAX_QUESTION_CHARS, OVER_LENGTH,
          "Question over the length cap."),
    # The visitor limit and the global spend cap go here.
    # The screen reads the whole prompt, hint included, as it did before the cap.
    Check("security_decline", lambda question, prompt: has_instruction_override(prompt), DECLINED,
          "Question declined."),
)

# Outcomes of a question refused before any model call: such a run has nothing to review or investigate.
REFUSED_OUTCOMES = frozenset(check.outcome for check in CHECKS)


def refusal(question: str, prompt: str) -> Check | None:
    """The first check, in order, that refuses the question; None when it passes them all."""
    return next((check for check in CHECKS if check.refuses(question, prompt)), None)


def saved_question(question: str) -> str:
    """The question as a run saves it: redacted, then cut to the cap so a padded question is not stored whole."""
    question = redact_pii(question)
    return question if len(question) <= MAX_QUESTION_CHARS else question[:MAX_QUESTION_CHARS] + "…"
