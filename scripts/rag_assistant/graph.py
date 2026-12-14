"""The graphs that LangGraph Studio and the CLI run.

rag_assistant: a question runs research → review → investigate (only when a score is below its
threshold). A reason about an earlier answer goes straight to investigate. When the investigator says
where the research agent should look, research runs once more with that hint and is reviewed again.
investigate_answer: the investigate step on its own, for a run ID and a reason.

The research graph and the investigator agent are separate graphs. Each node below names the one it
runs, so Studio draws it as an expandable subgraph and streams its steps.
"""

from contextlib import contextmanager
import logging
import os

from langgraph.graph import END, START, StateGraph
from langgraph_sdk.runtime import ServerRuntime
from langsmith import tracing_context
from typing_extensions import TypedDict

from scripts.monitoring import agent_run

from . import steps
from .investigator_agent.agent import agent as investigator
from .investigator_agent.utils.triggers import failed, feedback, thresholds
from .research_agent.agent import graph
from .research_agent.utils.models import ANSWER_MODEL

logger = logging.getLogger(__name__)


class Request(TypedDict, total=False):
    question: str | None
    reference_answer: str | None
    # Feedback on an earlier answer: this thread's last run unless a run_id is given.
    run_id: str
    reason: str | None


class AssistantState(Request, total=False):
    model: str
    answer: str
    # The cited answer as a dict, or None (see ResearchAnswer.cited).
    cited: dict | None
    trace: list[str]
    tool_calls: list[dict]
    review: dict | None
    investigation: dict | None
    # Set by investigate when a second attempt can help; research consumes it.
    retry: dict | None
    # After a retry: the original answer, its review and the diagnosis that prompted the retry.
    first_attempt: dict | None
    # Set when the retry gave no answer while the first attempt had one, so the user keeps the first.
    kept_first: dict | None


def route(state: AssistantState):
    if state.get("question") and state.get("reason"):
        raise ValueError("Ask a question or give a reason about an earlier answer, not both.")
    if state.get("question"):
        return "research"
    if state.get("reason"):
        if not state.get("run_id"):
            raise ValueError("Give the run_id of the answer to investigate.")
        return "investigate"
    raise ValueError("Enter a question, or a reason about an earlier answer.")


def keep_first(first, retry_run_id, trace, error=None):
    """Show the first attempt's saved answer, tool calls and review instead of the retry's."""
    kept = {"retry_run_id": retry_run_id, **({"retry_error": error} if error else {})}
    # After a user's reason the first answer has no review in this thread. Its saved scores stand and are
    # not graded again, so review says so rather than staying empty (which would send it to review).
    review = first["review"] or {"status": "kept_first", "detail": "The first answer's saved scores are unchanged."}
    return {**steps.saved_answer(first["run_id"]), "review": review, "trace": trace, "kept_first": kept}


def pipeline(research_graph, investigator_agent):
    # Check the thresholds before any paid model call.
    limits = thresholds()

    def research(state: AssistantState):
        retry = state.get("retry")
        # Inputs are consumed, so the next message in a Studio thread can be a question or a reason.
        consumed = {"question": None, "reference_answer": None, "investigation": None, "retry": None}
        try:
            # The run summary covers the research agent only, not grading or investigation.
            with agent_run(os.getenv("RAG_ANSWER_MODEL") or ANSWER_MODEL) as run:
                if retry:
                    result = steps.answer_again(research_graph, retry, run)
                else:
                    result = steps.answer(research_graph, state["question"], run, state.get("reference_answer"))
        except Exception as error:
            if not retry:
                raise
            # The first answer is saved, so a failed retry (a provider timeout, say) must not turn it into an error.
            logger.warning("Retry %s failed (%s); keeping the first answer", run.run_id, type(error).__name__)
            note = f"The retry failed ({type(error).__name__}), so the first answer is kept."
            return {**consumed, **keep_first(state["first_attempt"], run.run_id, [note], type(error).__name__)}
        declined = run.outcome == "security_decline"
        update = {**result, **consumed, "review": {"status": "declined"} if declined else None}
        if not retry:
            update["first_attempt"] = None
            update["kept_first"] = None
        elif steps.retry_lost_the_answer(run.outcome, state["first_attempt"]):
            # A retry must not replace cited findings with nothing.
            note = "The retry found no answer, so the first answer is kept."
            update.update(keep_first(state["first_attempt"], result["run_id"], [*result["trace"], note]))
        return update

    def review(state: AssistantState):
        return {"review": steps.review(state["run_id"], limits)}

    def investigate(state: AssistantState):
        if state.get("reason"):
            record = feedback(state["run_id"], state["reason"], agent=investigator_agent)
            update = {"investigation": record, "reason": None}
        else:
            review = steps.investigate_failures(state["run_id"], state["review"], limits, investigator_agent)
            record = review.get("investigation")
            update = {"review": review}
        retry = steps.retry_request(state["run_id"], record)
        if retry:
            update["first_attempt"] = {"run_id": state["run_id"], "answer": retry.pop("first_answer"),
                                       "cited": retry.pop("first_cited", None),
                                       "review": update.get("review"), "investigation": record, "hint": retry["hint"]}
        return {**update, "retry": retry}

    def after_research(state: AssistantState):
        return END if state["review"] else "review"

    def after_review(state: AssistantState):
        # A failed metric, no answer at all, or a stated gap is investigated. A retry that fails again ends
        # here; the user can still flag it with a reason. Empty thresholds turn automatic investigation off.
        review = state["review"]
        flagged = failed(review.get("metrics", {})) or review.get("no_answer") or review.get("stated_gap")
        return "investigate" if flagged and limits and not state.get("first_attempt") else END

    def after_investigate(state: AssistantState):
        return "research" if state.get("retry") else END

    builder = StateGraph(AssistantState, input_schema=Request)
    builder.add_node("research", research)
    builder.add_node("review", review)
    builder.add_node("investigate", investigate)
    builder.add_conditional_edges(START, route, ["research", "investigate"])
    builder.add_conditional_edges("research", after_research, ["review", END])
    builder.add_conditional_edges("review", after_review, ["investigate", END])
    builder.add_conditional_edges("investigate", after_investigate, ["research", END])
    return builder.compile()


@contextmanager
def make_graph(runtime: ServerRuntime):
    # Questions, references and feedback are user text. Keep the whole graph out of automatic traces.
    with tracing_context(enabled=False, parent=False):
        yield pipeline(graph, investigator)


class Feedback(TypedDict):
    run_id: str
    reason: str


class FeedbackResult(Feedback):
    investigation: dict


def investigate_feedback(state: Feedback):
    return {"investigation": feedback(state["run_id"], state["reason"], agent=investigator)}


feedback_builder = StateGraph(FeedbackResult, input_schema=Feedback)
feedback_builder.add_node("investigate", investigate_feedback)
feedback_builder.add_edge(START, "investigate")
feedback_builder.add_edge("investigate", END)
feedback_graph = feedback_builder.compile()


@contextmanager
def make_feedback_graph(runtime: ServerRuntime):
    # Feedback contains user text. Apply the same tracing boundary as a Studio question.
    with tracing_context(enabled=False, parent=False):
        yield feedback_graph
