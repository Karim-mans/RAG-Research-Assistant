"""Run the research agent for one golden while DeepEval records its trace."""

from deepeval.integrations.langchain import CallbackHandler
from deepeval.test_case import ToolCall

from scripts.rag_assistant.research_agent.runner import run_question
from scripts.rag_assistant.research_agent.utils.citations import render_body

# The argument judge sees only the call. Without the meaning of each parameter it read a query that names one
# month as a search for that month alone, although the months parameter searched both requested editions.
DESCRIPTIONS = {
    "search_articles": (
        "Searches the indexed archive. `query` ranks passages; it does not limit which editions are searched. "
        "`source_id` limits the publisher. `reference_months` searches each listed month's editions separately, "
        "so one call covers every listed month."),
    "read_context": ("Reads the paragraphs around a passage an earlier search returned, given its ref, or every "
                     "row of the table a table passage belongs to."),
    "read_workbook_cells": "Reads cell ranges on one sheet of a workbook an earlier search returned.",
}


def run(question, collection, archive=None):
    """Return the answer without its source list, and every tool call the agent made before answering."""
    saved = run_question(question, collection=collection, archive=archive, callbacks=[CallbackHandler()])
    calls = [ToolCall(name=c["name"], input_parameters=c["args"], description=DESCRIPTIONS.get(c["name"]))
             for c in saved.tool_calls if c["name"] != "finish_answer"]
    cited = saved.cited_answer()
    return render_body(cited) if cited else saved.actual_answer, calls


def structured(call):
    """Keep the search fields that ToolCorrectness compares exactly: publisher and reference months."""
    if call.name != "search_articles":
        return ToolCall(name=call.name, input_parameters={})
    args = call.input_parameters
    fields = {"source_id": args.get("source_id"), "reference_months": sorted(args.get("reference_months") or [])}
    return ToolCall(name=call.name, input_parameters={k: v for k, v in fields.items() if v})
