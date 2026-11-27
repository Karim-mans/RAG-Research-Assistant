"""Route the model's decision to the next graph node."""

from typing import Literal

from langgraph.graph import END

from .states import State


def after_decision(state: State) -> Literal["search", "read", "finish", "__end__"]:
    if "answer" in state:
        return END  # decide fell back to an earlier draft
    name = state["messages"][-1].tool_calls[0]["name"]
    if name == "search_articles":
        return "search"
    if name == "finish_answer":
        return "finish"
    return "read"


def after_finish(state: State) -> Literal["__end__", "decide"]:
    return END if "answer" in state else "decide"
