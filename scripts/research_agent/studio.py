"""LangGraph Studio entry point for questions about the local archive."""

from contextlib import contextmanager, nullcontext
import os

from langgraph.graph import END, START, StateGraph
from langgraph_sdk.runtime import ServerRuntime
from langsmith import tracing_context
from typing_extensions import NotRequired, TypedDict

from scripts.monitoring import agent_run

from .agent import graph
from scripts.investigator.live import ask_reviewed
from scripts.investigator.triggers import feedback
from .utils.models import ANSWER_MODEL


class Question(TypedDict):
    question: str
    reference_answer: NotRequired[str | None]


class StudioState(Question, total=False):
    model: str
    answer: str
    trace: list[str]
    run_id: str
    tool_calls: list[dict]
    review: dict


def studio_workflow(research_graph, run):
    def research(state: Question):
        result = ask_reviewed(research_graph, state["question"], run, state.get("reference_answer"))
        return {**result, "reference_answer": None}

    builder = StateGraph(StudioState, input_schema=Question)
    builder.add_node("research", research)
    builder.add_edge(START, "research")
    builder.add_edge("research", END)
    return builder.compile()


@contextmanager
def make_graph(runtime: ServerRuntime):
    # Studio also loads graphs to draw them and inspect schemas, before any question is run.
    model = os.getenv("RAG_ANSWER_MODEL") or ANSWER_MODEL
    monitor = agent_run(model) if runtime.access_context == "threads.create_run" else nullcontext()
    with monitor as run:
        yield studio_workflow(graph, run)


class Feedback(TypedDict):
    run_id: str
    reason: str


class FeedbackResult(Feedback):
    investigation: dict


def review_feedback(state: Feedback):
    return {"investigation": feedback(state["run_id"], state["reason"])}


feedback_builder = StateGraph(FeedbackResult, input_schema=Feedback)
feedback_builder.add_node("investigate", review_feedback)
feedback_builder.add_edge(START, "investigate")
feedback_builder.add_edge("investigate", END)
feedback_graph = feedback_builder.compile()


@contextmanager
def make_feedback_graph(runtime: ServerRuntime):
    # Feedback contains user text. Apply the same tracing boundary as a Studio question.
    with tracing_context(enabled=False, parent=False):
        yield feedback_graph
