"""Diagnose a saved answer using the research project's chat model and local tools."""

from pathlib import Path

from langchain.agents import create_agent
from langchain.agents.structured_output import ToolStrategy
from langsmith import tracing_context

from scripts.rag_assistant.research_agent.utils.models import llm
from scripts.retrieval.index import SearchIndex

from scripts.security_patterns import redact_pii

from .utils.data import load_trace
from .utils.objects import Diagnosis
from .utils.prompts import agent_system_prompt
from .utils.tools import LOOKUPS, TOOLS, answers_file

agent = create_agent(
    # Its messages are returned and can be saved, so they carry no response headers (the gateway's cost, but also the
    # provider's account headers); its calls are priced from their tokens (monitoring.ModelCalls).
    model=llm.model_copy(update={"max_tokens": 5000, "include_response_headers": False}),
    tools=TOOLS,
    system_prompt=agent_system_prompt,
    response_format=ToolStrategy(Diagnosis),
)


def investigate(run_id: str, reason: str, **options) -> Diagnosis:
    """Diagnose one run, optionally comparing it with a working run from another experiment."""
    return run_investigation(run_id, reason, **options)["structured_response"]


def run_investigation(run_id: str, reason: str, *, run_dir: Path | None = None,
                      working_run_id: str | None = None, working_run_dir: Path | None = None,
                      index: SearchIndex | None = None, graph=None) -> dict:
    """Return the agent's final state: its messages, including tool results, and the Diagnosis.

    index is the one the run answered from (the full index by default); the archive lookups read it, within the
    run's saved cutoff when it has one.
    graph is the investigator agent to run; it defaults to the one defined above. The evals read the
    messages to check that a diagnosis mentions only refs and searches the investigator actually saw.
    """
    if working_run_dir and not working_run_id:
        raise ValueError("Supply a working run ID with its experiment directory.")
    if run_id == working_run_id:
        raise ValueError("Choose distinct suspect and working run IDs.")

    exports = {run_id: answers_file(run_dir)}
    message = f"Investigate this answer, run {run_id}.\nTrigger supplied for review: {redact_pii(reason)}"
    if working_run_id:
        exports[working_run_id] = answers_file(working_run_dir or run_dir)
        message += f"\nCompare it with working run {working_run_id}."
    message += "\nCheck the saved evidence to determine whether the concern is supported."

    # Resolve the selected runs locally before making a model call.
    traces = {selected_id: load_trace(path, selected_id) for selected_id, path in exports.items()}
    cutoff = traces[run_id].cutoff
    if working_run_id and cutoff and not (traces[working_run_id].cutoff or "9999-12-31") <= cutoff:
        # The working run's evidence is shown too, so it must not reach past the investigated run's cutoff.
        raise ValueError("Compare a run with a cutoff only with a working run limited to the same date or earlier.")
    # The archive lookups keep to the investigated run's cutoff, so no later document reaches the investigator.
    config = {"recursion_limit": 24, "configurable": {"investigator_exports": exports, "investigator_index": index,
                                                      "investigator_lookups": {"left": LOOKUPS},
                                                      "investigator_cutoff": cutoff}}
    with tracing_context(enabled=False, parent=False):
        return (graph or agent).invoke({"messages": [("user", message)]}, config=config)
