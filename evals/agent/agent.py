"""Run the research agent for one golden while DeepEval records its trace."""

import os

from deepeval.integrations.langchain import CallbackHandler
from deepeval.test_case import ToolCall

from scripts.monitoring import agent_run
from scripts.rag_assistant.research_agent.agent import graph
from scripts.rag_assistant.research_agent.runner import ask_local
from scripts.rag_assistant.research_agent.utils.models import ANSWER_MODEL

RELEASE_FIELDS = ("release_family", "title_contains", "months", "steo_section")
FILING_FIELDS = ("company", "period", "statement")


def run(question, collection, archive=None):
    """Return the answer without its source list, and every tool call the agent made before answering."""
    with agent_run(os.getenv("RAG_ANSWER_MODEL") or ANSWER_MODEL) as monitored:
        response = ask_local(graph.with_config(callbacks=[CallbackHandler()]), question, monitored,
                             collection=collection, archive=archive)
    calls = [ToolCall(name=c["name"], input_parameters=c["args"])
             for c in response.tool_calls if c["name"] != "finish_answer"]
    return response.answer.partition("\n\n[P")[0], calls


def structured(call):
    """Keep the search fields that ToolCorrectness compares exactly: publisher, release lookup and filing."""
    if call.name != "search_articles":
        return ToolCall(name=call.name, input_parameters={})
    args = call.input_parameters
    fields = {"source_id": args.get("source_id")}
    if releases := args.get("monthly_releases"):
        releases = {**releases, "months": sorted(releases.get("months") or [])}
        fields["monthly_releases"] = {k: releases[k] for k in RELEASE_FIELDS if releases.get(k)}
    if filing := args.get("filing"):
        fields["filing"] = {k: filing[k] for k in FILING_FIELDS if filing.get(k)}
    return ToolCall(name=call.name, input_parameters={k: v for k, v in fields.items() if v})
