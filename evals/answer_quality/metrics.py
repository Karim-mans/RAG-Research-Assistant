"""The four answer metrics. Correctness grades the answer against the question and the reference."""

from deepeval.metrics import AnswerRelevancyMetric, ContextualRelevancyMetric, FaithfulnessMetric, GEval
from deepeval.test_case import LLMTestCase, SingleTurnParams

from scripts.rag_assistant.research_agent.utils.citations import cited_parts, render_body
from scripts.security_patterns import redact_pii

from .files import CORRECTNESS_RUBRIC, THRESHOLD  # noqa: F401 - re-exported for callers


# Change CORRECTNESS_RUBRIC (files.py) whenever these steps or the judge's inputs change.
# v1 compared the answer with the reference alone. Without the question, the judge could not tell what was asked,
# and it marked answers down for omitting background the reference happened to include, such as who made an estimate.
# v3 adds the last step: v2 listed the required parts but let an answer missing one of them still pass.
CORRECTNESS_STEPS = [
    "Read the question in the input. List its required parts: each figure, period, place, comparison, explanation "
    "or status the question explicitly asks for. Where the expected output says that something the question asks for "
    "is unavailable, and why, stating that and why is a required part. Caveats the question does not ask about are "
    "optional.",
    "Treat the expected output's other details, such as who produced an estimate, exact shares the question did not "
    "ask for, vote tallies or background, as optional: their absence must not lower the score.",
    "Check each required part in the actual output: the same figure, unit, period, place and direction. Accept "
    "equivalent wording, rounding and notation, for example 3-1/2 to 3-3/4 percent for 3.50%-3.75%.",
    "Lower the score heavily for a material error: a wrong figure, unit, period, place or direction, a forecast "
    "presented as an outcome, or a figure given where the expected output says it is unavailable.",
    "Do not penalise details the question itself supplies, or accurate additions that do not contradict the expected "
    "output.",
    "If the actual output declines or says it cannot verify an answer while the expected output gives the required "
    "facts, score it low.",
    "If any required part is missing, wrong or left as a hedge such as 'could not find', score at most 6 out of 10 "
    "however good the rest is; give partial credit below that. Score 7 or more only when every required part is "
    "present and right.",
]


def make_metrics(model):
    options = {"model": model, "threshold": THRESHOLD}
    return {
        "answer_relevancy": AnswerRelevancyMetric(**options),
        "faithfulness": FaithfulnessMetric(**options),
        "context_relevancy": ContextualRelevancyMetric(**options),
        "correctness": GEval(
            name="Correctness",
            evaluation_steps=CORRECTNESS_STEPS,
            evaluation_params=[SingleTurnParams.INPUT, SingleTurnParams.ACTUAL_OUTPUT, SingleTurnParams.EXPECTED_OUTPUT],
            **options,
        ),
    }


def test_case(row):
    context = row["context"]
    # The judge grades the claims and the evidence gap; the source list below them is the application's.
    cited = cited_parts(row)
    body = render_body(cited) if cited else row["actual_answer"]
    return LLMTestCase(name=str(row["id"]), input=redact_pii(row["question"]), actual_output=body,
                       expected_output=redact_pii(row["expected_answer"]) if row.get("expected_answer") else None,
                       retrieval_context=[context] if isinstance(context, str) else context)
