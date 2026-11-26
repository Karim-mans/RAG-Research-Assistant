"""The four metrics from RAG_eval, using the same reference-answer rubric."""

from deepeval.metrics import AnswerRelevancyMetric, ContextualRelevancyMetric, FaithfulnessMetric, GEval
from deepeval.test_case import LLMTestCase, SingleTurnParams

from scripts.security_patterns import redact_pii

from .files import THRESHOLD


def make_metrics(model):
    options = {"model": model, "threshold": THRESHOLD}
    return {
        "answer_relevancy": AnswerRelevancyMetric(**options),
        "faithfulness": FaithfulnessMetric(**options),
        "context_relevancy": ContextualRelevancyMetric(**options),
        "correctness": GEval(
            name="Correctness",
            criteria="Determine whether the actual output is factually correct based on the expected output",
            evaluation_params=[SingleTurnParams.ACTUAL_OUTPUT, SingleTurnParams.EXPECTED_OUTPUT],
            **options,
        ),
    }


def test_case(row):
    context = row["context"]
    # Source URLs and snapshot labels are rendered below the answer by the application.
    body = row["actual_answer"].partition("\n\n[P")[0]
    return LLMTestCase(name=str(row["id"]), input=redact_pii(row["question"]), actual_output=body,
                       expected_output=redact_pii(row["expected_answer"]) if row.get("expected_answer") else None,
                       retrieval_context=[context] if isinstance(context, str) else context)
