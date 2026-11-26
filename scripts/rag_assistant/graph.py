"""The graphs that LangGraph Studio and the CLI run.

rag_assistant: a question runs research → review → investigate (only when a score is below its
threshold). A reason about an earlier answer goes straight to investigate.
investigate_answer: the investigate step on its own, for a run ID and a reason.

The research graph and the investigator agent are separate graphs. Each node below names the one it
runs, so Studio draws it as an expandable subgraph and streams its steps.
"""

from contextlib import contextmanager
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


class Request(TypedDict, total=False):
    question: str | None
    reference_answer: str | None
    # Feedback on an earlier answer: this thread's last run unless a run_id is given.
    run_id: str
    reason: str | None


class AssistantState(Request, total=False):
    model: str
    answer: str
    trace: list[str]
    tool_calls: list[dict]
    review: dict | None
    investigation: dict | None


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


def pipeline(research_graph, investigator_agent):
    # Check the thresholds before any paid model call.
    limits = thresholds()

    def research(state: AssistantState):
        # The run summary covers the research agent only, not grading or investigation.
        with agent_run(os.getenv("RAG_ANSWER_MODEL") or ANSWER_MODEL) as run:
            result = steps.answer(research_graph, state["question"], run, state.get("reference_answer"))
        declined = run.outcome == "security_decline"
        # Inputs are consumed, so the next message in a Studio thread can be a question or a reason.
        return {**result, "question": None, "reference_answer": None, "investigation": None,
                "review": {"status": "declined"} if declined else None}

    def review(state: AssistantState):
        return {"review": steps.review(state["run_id"], limits)}

    def investigate(state: AssistantState):
        if state.get("reason"):
            record = feedback(state["run_id"], state["reason"], agent=investigator_agent)
            return {"investigation": record, "reason": None}
        return {"review": steps.investigate_failures(state["run_id"], state["review"], limits, investigator_agent)}

    def after_research(state: AssistantState):
        return END if state["review"] else "review"

    def after_review(state: AssistantState):
        return "investigate" if failed(state["review"].get("metrics", {})) else END

    builder = StateGraph(AssistantState, input_schema=Request)
    builder.add_node("research", research)
    builder.add_node("review", review)
    builder.add_node("investigate", investigate)
    builder.add_conditional_edges(START, route, ["research", "investigate"])
    builder.add_conditional_edges("research", after_research, ["review", END])
    builder.add_conditional_edges("review", after_review, ["investigate", END])
    builder.add_edge("investigate", END)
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
