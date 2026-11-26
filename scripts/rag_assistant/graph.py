"""The reviewed research pipeline that LangGraph Studio and the CLI both run.

rag_assistant: research → review → investigate (only when a score is below its threshold).
investigate_answer: investigate a saved run from a user's reason.

The research graph and the investigator agent are separate graphs. Each node below names the one it
runs, so Studio draws it as an expandable subgraph and streams its steps.
"""

from contextlib import contextmanager, nullcontext
import os

from langgraph.graph import END, START, StateGraph
from langgraph_sdk.runtime import ServerRuntime
from langsmith import tracing_context
from typing_extensions import NotRequired, TypedDict

from scripts.monitoring import agent_run

from . import steps
from .investigator_agent.agent import agent as investigator
from .investigator_agent.utils.triggers import failed, feedback, thresholds
from .research_agent.agent import graph
from .research_agent.utils.models import ANSWER_MODEL


class Question(TypedDict):
    question: str
    reference_answer: NotRequired[str | None]


class StudioState(Question, total=False):
    model: str
    answer: str
    trace: list[str]
    run_id: str
    tool_calls: list[dict]
    review: dict | None


def pipeline(research_graph, investigator_agent, run):
    # Check the thresholds before any paid model call.
    limits = thresholds()

    def research(state: Question):
        result = steps.answer(research_graph, state["question"], run, state.get("reference_answer"))
        # Reset the previous question's review and reference when a Studio thread asks again.
        declined = run.outcome == "security_decline"
        return {**result, "reference_answer": None, "review": {"status": "declined"} if declined else None}

    def review(state: StudioState):
        return {"review": steps.review(state["run_id"], limits)}

    def investigate(state: StudioState):
        return {"review": steps.investigate_failures(state["run_id"], state["review"], limits, investigator_agent)}

    def after_research(state: StudioState):
        return END if state["review"] else "review"

    def after_review(state: StudioState):
        return "investigate" if failed(state["review"].get("metrics", {})) else END

    builder = StateGraph(StudioState, input_schema=Question)
    builder.add_node("research", research)
    builder.add_node("review", review)
    builder.add_node("investigate", investigate)
    builder.add_edge(START, "research")
    builder.add_conditional_edges("research", after_research, ["review", END])
    builder.add_conditional_edges("review", after_review, ["investigate", END])
    builder.add_edge("investigate", END)
    return builder.compile()


@contextmanager
def make_graph(runtime: ServerRuntime):
    # Studio also loads graphs to draw them and inspect schemas, before any question is run.
    model = os.getenv("RAG_ANSWER_MODEL") or ANSWER_MODEL
    monitor = agent_run(model) if runtime.access_context == "threads.create_run" else nullcontext()
    with monitor as run:
        yield pipeline(graph, investigator, run)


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
