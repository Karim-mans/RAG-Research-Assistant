"""Graph for researching a question in the indexed archive."""

from langgraph.graph import START, StateGraph

from .utils.edges import after_decision, unless_answered
from .utils.nodes import decide, finish, read, search
from .utils.states import AgentContext, State


builder = StateGraph(State, context_schema=AgentContext)
builder.add_node("decide", decide)
builder.add_node("search", search)
builder.add_node("read", read)
builder.add_node("finish", finish)

builder.add_edge(START, "decide")
builder.add_conditional_edges("decide", after_decision)
builder.add_conditional_edges("search", unless_answered)
builder.add_edge("read", "decide")
builder.add_conditional_edges("finish", unless_answered)

graph = builder.compile()
