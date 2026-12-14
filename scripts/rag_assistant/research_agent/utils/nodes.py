"""The four steps in the research graph."""

import json
from dataclasses import asdict

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.runtime import Runtime
from openai import OpenAIError
from pydantic import ValidationError

from scripts.security_patterns import evidence_for_model, has_instruction_override, redact_pii, redact_tool_values

from . import coverage, tools
from .citations import cite, render, screened
from .objects import CitedAnswer
from .models import llm
from .prompts import INSTRUCTIONS
from .states import AgentContext, State


MAX_RETRIEVALS = 4
# An edition lookup or a publisher filter can miss the publication that answers the question, such as a news
# article about an outlook. Before the agent gives up or states a gap, it gets one search without them.
OPEN_SEARCH = ("Every search so far was limited to {scope}. Before finishing, run one search_articles with neither "
               "reference_months nor source_id: the answer may be in another publication. Then finish with what you found.")


def open_search_done(run):
    return any(not s.get("source_id") and not s.get("requested", {}).get("reference_months") for s in run.searches.values())


def as_dict(cited):
    """Graph state holds the cited answer as a plain dict, as runs save it."""
    return asdict(cited) if cited else None


def needs_open_search(run, draft, ctx):
    """True once per run: finishing with no claims after filtered searches only.

    An answer with claims and a stated gap is left to review: sending a good answer back made it longer
    and, in a development run, cost three answers that the model then failed to complete.
    """
    if draft.claims or run.search_nudges or not run.searches or open_search_done(run):
        return False
    return not (ctx.filters and ctx.filters.source_id)  # the caller limited the publisher: no open search


def decide(state: State, runtime: Runtime[AgentContext]):
    """Search first, then let the model choose until it must finish."""
    run = runtime.context.run
    required = None
    available = tools.TOOLS
    review = run.coverage
    if run.retrievals == 0:
        # The first search lists the question's parts; with the coverage check it also lists what each must answer.
        required = "search_articles"
        available = tools.FIRST_TOOLS
        if coverage.enabled():
            run.coverage = {}
            available = coverage.FIRST_TOOLS
    elif review and review.get("action") in {"search", "revise"}:
        if review["action"] == "search" and run.retrievals == review["at_retrieval"]:
            return {"messages": [coverage.followup_call(review)]}
        available = coverage.FINAL_TOOLS
        required = "finish_answer"
    elif review and review.get("needs") and run.retrievals == MAX_RETRIEVALS - 1:
        # Review a provisional answer while one targeted search is still possible.
        required = "finish_answer"
    elif run.open_search_due:
        # The finish step asked for one search without filters; it may exceed the usual search limit by one.
        required = "search_articles"
    elif run.retrievals >= MAX_RETRIEVALS or run.citation_repairs:
        required = "finish_answer"
    client = runtime.context.client
    model = llm if client is None else llm.model_copy(update={"root_client": client})
    model = model.bind_tools(available, strict=True, tool_choice=required or "required", parallel_tool_calls=False)
    messages = state["messages"]
    if available is coverage.FINAL_TOOLS:
        messages = coverage.revision_messages(messages, review)
    try:
        with run.usage.measure_call():
            response = model.invoke([SystemMessage(content=INSTRUCTIONS), *messages], model=run.model)
        if response.usage_metadata:
            run.usage.record_tokens(response.usage_metadata["input_tokens"], response.usage_metadata["output_tokens"])
        return {"messages": [checked_tool_message(response, required)]}
    except (OpenAIError, RuntimeError):
        if run.fallback is None:
            raise
        return fallback_answer(run)


def fallback_answer(run):
    """The draft saved before the open-search nudge, returned when a later step fails."""
    run.outcome = run.fallback["outcome"]
    return {"answer": run.fallback["answer"], "cited": run.fallback["cited"], "trace": ["The step after the open search failed; the earlier draft is returned."]}


def checked_tool_message(response, required):
    """Replay the selected tool with screened arguments and its encrypted reasoning."""
    completed = response.response_metadata.get("status") == "completed"
    if not completed or len(response.tool_calls) != 1 or response.invalid_tool_calls:
        status = response.response_metadata.get("status")
        reason = (response.response_metadata.get("incomplete_details") or {}).get("reason")
        raise RuntimeError("The answer model did not complete a tool call "
                           f"(status {status}, reason {reason}, {len(response.tool_calls)} calls). Try the question again.")
    call = response.tool_calls[0]
    if not call["id"]:
        raise RuntimeError("The answer model returned a tool call without an ID.")
    if call["name"] not in tools.BY_NAME or (required and call["name"] != required):
        raise RuntimeError("The answer model requested an unavailable tool.")

    # Responses also puts the raw arguments in content. Rebuild from the screened call once.
    reasoning = [
        {"type": "reasoning", "id": block["id"], "summary": [], "encrypted_content": block["encrypted_content"]}
        for block in response.content
        if isinstance(block, dict) and block.get("type") == "reasoning" and block.get("encrypted_content")
    ]
    return AIMessage(content=reasoning, tool_calls=[{**call, "args": redact_tool_values(call["args"])}])


def tool_reply(call, payload):
    return ToolMessage(content=json.dumps(payload, ensure_ascii=False), tool_call_id=call["id"])


def evidence_update(call, event, found=None, message=None):
    """Keep originals for citation checks and send screened passages to the model."""
    visible, originals = {}, {}
    for ref, source in (found or {}).items():
        passage = evidence_for_model(source)
        if passage is not None:
            visible[ref] = passage
            originals[ref] = source
    if found and not visible:
        message = "No usable source evidence was returned."
    event = redact_pii(event)
    payload = dict(visible)
    if message or not visible:
        payload["message"] = message or event
    reply = tool_reply(call, payload)
    return {"messages": [reply], "trace": [event], "evidence": originals}


def invoke_tool(selected, call, state, ctx):
    # The model controls tool arguments. The graph supplies the archive, run and retrieved evidence.
    config = {"configurable": {"research_state": state, "research_context": ctx}}
    return selected.invoke(call["args"], config=config)


def search(state: State, runtime: Runtime[AgentContext]):
    """Search the archive for passages that can answer the question."""
    ctx = runtime.context
    ctx.run.retrievals += 1
    call = state["messages"][-1].tool_calls[0]
    selected = tools.search_articles
    if ctx.run.retrievals == 1:  # the first search runs each part of the question separately
        selected = coverage.planned_search if ctx.run.coverage is not None else tools.plan_searches
    try:
        result = invoke_tool(selected, call, state, ctx)
    except (OpenAIError, RuntimeError, ValueError):
        # A failed rerank or embedding call after the open-search nudge must not discard the draft.
        if ctx.run.fallback is None:
            raise
        return fallback_answer(ctx.run)
    ctx.run.open_search_due = False
    return evidence_update(call, *result)


def read(state: State, runtime: Runtime[AgentContext]):
    """Inspect a source that a previous search returned."""
    ctx = runtime.context
    ctx.run.retrievals += 1
    call = state["messages"][-1].tool_calls[0]
    name, ref = call["name"], call["args"]["ref"]
    if not state["evidence"].get(ref):
        return evidence_update(call, f"{name} → choose a passage ref returned by search.")
    try:
        result = invoke_tool(tools.BY_NAME[name], call, state, ctx)
    except (OSError, ValueError) as error:
        detail = str(error)
        message = None if has_instruction_override(detail) else redact_pii(detail)
        return evidence_update(call, f"{name} for {ref} → source read failed.", message=message)
    return evidence_update(call, *result)


def finish(state: State, runtime: Runtime[AgentContext]):
    """Return a cited answer or ask the model for one citation repair."""
    run = runtime.context.run
    call = state["messages"][-1].tool_calls[0]
    try:
        review = run.coverage
        revising = review and review.get("action") in {"search", "revise"}
        selected = coverage.revised_finish if revising else tools.finish_answer
        draft, cited = invoke_tool(selected, call, state, runtime.context)
        cited = screened(cited)
        answer = render(cited)
        if has_instruction_override(answer):
            raise ValueError("Return only research findings and supporting references.")
        if revising:
            missing = coverage.unresolved_parts(review, draft, state["evidence"], draft.resolutions)
            if missing:
                detail = "Could not verify from the retrieved evidence: " + "; ".join(missing) + "."
                if draft.claims:
                    draft.limitation = " ".join(filter(None, [draft.limitation, detail]))
                    cited = screened(cite(draft, state["evidence"]))
                else:
                    # A refusal with a coverage gap keeps the gap as data: a cited answer with no claims.
                    cited = CitedAnswer([], redact_pii(detail))
                answer = render(cited)
        elif review and review.get("needs"):
            question = next(m.content for m in state["messages"] if isinstance(m, HumanMessage))
            model = llm if runtime.context.client is None else llm.model_copy(update={"root_client": runtime.context.client})
            try:
                feedback = coverage.check(model, run, question, draft, state["evidence"], MAX_RETRIEVALS)
            except (OpenAIError, ValueError, RuntimeError, KeyError) as error:
                review.update(action="review_error", error=type(error).__name__)
                feedback = None
            if feedback:
                return {"messages": [tool_reply(call, feedback)], "trace": [f"Coverage check → {review['action']}."]}
        if not revising and needs_open_search(run, draft, runtime.context):
            run.search_nudges += 1
            run.open_search_due = True
            # If anything after the nudge fails, the user still gets this draft rather than an error.
            run.fallback = {"answer": answer, "cited": as_dict(cited),
                            "outcome": "cited_answer" if draft.claims else "insufficient_evidence"}
            scope = ", ".join(sorted({s.get("source_id") or "the requested editions" for s in run.searches.values()}))
            return {"messages": [tool_reply(call, {"instruction": OPEN_SEARCH.format(scope=scope)})],
                    "trace": ["Asked for one search without filters before finishing."]}
        run.outcome = "cited_answer" if draft.claims else "insufficient_evidence"
    except ValueError as error:
        if not run.citation_repairs:
            run.citation_repairs += 1
            reason = "Invalid answer format." if isinstance(error, ValidationError) else str(error)
            repair = {"error": reason, "available_refs": list(state["evidence"]),
                      "instruction": "Correct the citation and keep supported findings. "
                                     "If only part of the question is supported, report that part and describe the gap."}
            return {"messages": [tool_reply(call, repair)], "trace": ["Requested a citation correction."]}
        run.outcome = "citation_failure"
        answer, cited = "The model could not produce verifiable citations for this answer.", None
    return {"answer": answer, "cited": as_dict(cited), "trace": ["Finish answer."]}
