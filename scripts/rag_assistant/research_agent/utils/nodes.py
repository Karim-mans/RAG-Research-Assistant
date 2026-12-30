"""The four steps in the research graph."""

import json
import re

from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from langgraph.runtime import Runtime
from openai import OpenAIError
from pydantic import ValidationError

from scripts.gateway import reported_cost
from scripts.security_patterns import evidence_for_model, has_instruction_override, redact_pii, redact_tool_values
from scripts.sources.permissions import stop_if_taken_off

from . import question_checks, tools
from .citations import render, screened
from .figures import is_figure_ref
from .models import as_of_date, llm
from .objects import CitedAnswer
from .prompts import CORRECTION, instructions
from .states import AgentContext, State
from .wording import held_claims


MAX_RETRIEVALS = 4
# An edition lookup or a publisher filter can miss the publication that answers the question, such as a news
# article about an outlook. Before the agent gives up or states a gap, it gets one search without them.
OPEN_SEARCH = ("Every search so far was limited to {scope}. Before finishing, run one search_articles with neither "
               "reference_months nor source_id: the answer may be in another publication. Then finish with what you found.")


# The trace line of a run that returned an earlier draft because a later call failed.
CUT_SHORT = "The step after the open search failed; the earlier draft is returned."
# The same when it was the correction of a briefing's statements that failed.
UNCORRECTED = "The correction failed; the statements that passed are returned."


def open_search_done(run):
    return any(not s.get("source_id") and not s.get("requested", {}).get("reference_months") for s in run.searches.values())


def needs_open_search(run, draft, ctx):
    """True once per run: finishing with no claims after filtered searches only, or when every search was turned away
    for its publisher.

    An answer with claims and a stated gap is left to review: sending a good answer back made it longer
    and, in a development run, cost three answers that the model then failed to complete.
    """
    if draft.claims or run.search_nudges or not (run.searches or run.turned_away) or open_search_done(run):
        return False
    return not (ctx.filters and ctx.filters.source_id)  # the caller limited the publisher: no open search


def decide(state: State, runtime: Runtime[AgentContext]):
    """Search first, then let the model choose until it must finish."""
    run = runtime.context.run
    # Every message goes to the model again, so a run that has read text taken off since cannot go on.
    withheld = runtime.context.withheld()
    stop_if_taken_off(state.get("evidence") or {}, withheld)
    required = None
    available = tools.TOOLS
    if run.retrievals == 0:
        # The first search lists the question's parts.
        required = "search_articles"
        available = tools.FIRST_TOOLS
    elif run.open_search_due:
        # The finish step asked for one search without filters; it may exceed the usual search limit by one.
        required = "search_articles"
    elif run.retrievals >= MAX_RETRIEVALS or run.citation_repairs or run.correction_due:
        required = "finish_answer"
    client = runtime.context.client
    model = llm if client is None else llm.model_copy(update={"root_client": client})
    model = model.bind_tools(available, strict=True, tool_choice=required or "required", parallel_tool_calls=False)
    messages = state["messages"]
    requested = run.model
    if run.repair_due:
        # Only the repair call after a failed citation check goes to the stronger model; later calls, such as
        # an open search the repaired answer leads to, return to the run's model.
        run.repair_due = False
        if run.escalation_model:
            requested = run.escalation_model
            run.escalated = run.escalated or "citation_repair"
    try:
        with run.usage.measure_call(requested):
            prompt = instructions(as_of_date(runtime.context.as_of), runtime.context.latest_editions,
                                  runtime.context.figures, withheld, runtime.context.briefing)
            system = SystemMessage(content=prompt)
            response = model.invoke([system, *messages], model=requested)
        # LangChain reports cached input as input_token_details.cache_read (the SDK's cached_tokens).
        if usage := response.usage_metadata:
            run.usage.record_tokens(usage["input_tokens"], usage["output_tokens"],
                                    (usage.get("input_token_details") or {}).get("cache_read"))
        run.usage.record_cost(reported_cost(response.response_metadata.get("headers")))
        return {"messages": [checked_tool_message(response, required)]}
    except (OpenAIError, RuntimeError):
        if run.fallback is None:
            raise
        return fallback_answer(run)


def fallback_answer(run):
    """The draft saved before the open-search nudge or a correction, returned when a later step fails."""
    run.outcome = run.fallback["outcome"]
    return {"answer": run.fallback["answer"], "cited": run.fallback["cited"],
            "trace": [UNCORRECTED if run.correction_due else CUT_SHORT]}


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
        selected = tools.plan_searches
    try:
        result = invoke_tool(selected, call, state, ctx)
    except (OpenAIError, RuntimeError, ValueError):
        # A failed rerank or embedding call after the open-search nudge must not discard the draft.
        if ctx.run.fallback is None:
            raise
        return fallback_answer(ctx.run)
    ctx.run.open_search_due = False
    if selected is tools.plan_searches and ctx.scope is not None:
        # The scope check ran alongside this first search; an out-of-scope question ends here, before any answer.
        verdict = question_checks.settle_scope_check(ctx.run, ctx.scope, question_checks.SCOPE_WAIT_SECONDS)
        if verdict["verdict"] == "out_of_scope":
            ctx.run.outcome = "out_of_scope"
            return {"answer": question_checks.OUT_OF_SCOPE, "cited": None, "trace": ["Question out of scope."]}
        if verdict["verdict"] == "needs_detail" and ctx.clarify:
            # The question cannot be answered well without a detail the visitor did not give: ask for it instead.
            ctx.run.outcome = "needs_detail"
            return {"answer": question_checks.CLARIFYING_QUESTIONS[verdict["detail"]], "cited": None,
                    "trace": [f"Asked the visitor for the missing {verdict['detail']}."]}
    return evidence_update(call, *result)


def read(state: State, runtime: Runtime[AgentContext]):
    """Inspect a source that a previous search returned."""
    ctx = runtime.context
    ctx.run.retrievals += 1
    call = state["messages"][-1].tool_calls[0]
    name, ref = call["name"], call["args"]["ref"]
    if not state["evidence"].get(ref):
        return evidence_update(call, f"{name} → choose a passage ref returned by search.")
    if is_figure_ref(ref):
        return evidence_update(call, f"{name} → {ref} is a checked figure, not a passage: there is nothing more to read.")
    try:
        result = invoke_tool(tools.BY_NAME[name], call, state, ctx)
    except (OSError, ValueError) as error:
        detail = str(error)
        message = None if has_instruction_override(detail) else redact_pii(detail)
        return evidence_update(call, f"{name} for {ref} → source read failed.", message=message)
    return evidence_update(call, *result)


def lacking(claims):
    return " ".join(f'"{each["statement"]}" lacks support for: {", ".join(each["missing"])}.' for each in claims)


def ask_correction(run, call, cited, answer, refs):
    """Send the statements left out of a briefing's answer back once. What passed is kept, and is the answer if the next
    call fails."""
    run.sent_back, run.correction_due = run.left_out, True
    run.fallback = {"answer": answer, "cited": cited.to_dict(), "outcome": "cited_answer"}
    message = {"error": f"The cited sources do not give what these statements say. {lacking(run.sent_back)}",
               "available_refs": refs, "instruction": CORRECTION}
    return {"messages": [tool_reply(call, message)],
            "trace": [f"Sent back for a figure or date their source does not give: {len(run.sent_back)}."]}


def words_of(statement):
    """Its words of three letters or more: not its figures, which a correction changes."""
    return set(re.findall(r"[^\W\d_]{3,}", statement.lower()))


def corrects(statement, waiting):
    """The statement sent back (its number in `waiting`) that this one corrects: the one that holds most of its words,
    at least half. None for a statement of the model's own."""
    words = words_of(statement)
    shared = {number: len(words & words_of(each["statement"])) for number, each in waiting.items()}
    best = max(shared, key=shared.get, default=None)
    return best if best is not None and words and 2 * shared[best] >= len(words) else None


def corrected(state, runtime):
    """The statements that passed, with those of the correction that now pass too; any other stays left out, as it was
    sent back. Each is checked on its own, so one with a quote that is not real costs the others nothing. The correction
    adds nothing else: each statement must correct one that was sent back, and only one may."""
    run, call = runtime.context.run, state["messages"][-1].tool_calls[0]
    without, kept, evidence = fallback_answer(run), CitedAnswer(**run.fallback["cited"]), {}
    run.correction_due = False
    waiting, corrects_which, new, sources = dict(enumerate(run.sent_back)), {}, [], {}
    said, claims = {claim["statement"] for claim in kept.claims}, call["args"].get("claims")
    for claim in claims if isinstance(claims, list) else ():
        try:
            alone = {**call, "args": {"claims": [claim], "limitation": None}}
            _, cited, moved = invoke_tool(tools.finish_answer, alone, state, runtime.context)
        except ValueError:
            continue
        cited = screened(cited)
        statement = cited.claims[0]["statement"]
        number = None if statement in said else corrects(statement, waiting)
        if number is None:
            continue
        del waiting[number]
        said.add(statement)
        corrects_which[statement] = number
        evidence |= moved
        new, sources = new + cited.claims, {**sources, **cited.sources}
    merged, _ = held_claims(CitedAnswer(kept.claims + new, kept.gap, {**kept.sources, **sources}),
                            {**state["evidence"], **evidence}, as_of_date(runtime.context.as_of).isoformat())
    answer = render(merged)
    done = {corrects_which[claim["statement"]] for claim in merged.claims if claim["statement"] in corrects_which}
    if not done or has_instruction_override(answer):
        return {**without, "evidence": evidence}
    run.left_out = [each for number, each in enumerate(run.sent_back) if number not in done]
    run.outcome = "cited_answer"
    note = f"Finish answer. Statements corrected: {len(done)} of {len(run.sent_back)}."
    return {"answer": answer, "cited": merged.to_dict(), "trace": [note], "evidence": evidence}


def finish(state: State, runtime: Runtime[AgentContext]):
    """Return a cited answer or ask the model for one citation repair. A claim whose quotes are real but whose own
    numbers, units or dates its sources do not give is left out of the answer (wording.held_claims); the repair is for an
    answer with none left. In a briefing's question such claims go back once first (ask_correction)."""
    run = runtime.context.run
    if run.correction_due:
        return corrected(state, runtime)
    call, briefing = state["messages"][-1].tool_calls[0], runtime.context.briefing
    run.left_out, second_chance = [], False  # the check's own chance, whether or not a quote was repaired before
    try:
        # A citation may move to a table passage no search returned; it joins the evidence, so the run saves it.
        draft, cited, moved = invoke_tool(tools.finish_answer, call, state, runtime.context)
        cited = screened(cited)
        if draft.claims:
            today = as_of_date(runtime.context.as_of).isoformat()
            cited, run.left_out = held_claims(cited, {**state["evidence"], **moved}, today)
            if not cited.claims:
                if briefing and not run.sent_back:
                    run.sent_back, second_chance = run.left_out, True
                raise ValueError(f"The cited sources do not give what these statements say. {lacking(run.left_out)}")
        answer = render(cited)
        if has_instruction_override(answer):
            raise ValueError("Return only research findings and supporting references.")
        if needs_open_search(run, draft, runtime.context):
            run.search_nudges += 1
            run.open_search_due = True
            # If anything after the nudge fails, the user still gets this draft rather than an error.
            run.fallback = {"answer": answer, "cited": cited and cited.to_dict(),
                            "outcome": "cited_answer" if draft.claims else "insufficient_evidence"}
            searched = {s.get("source_id") or "the requested editions" for s in run.searches.values()}
            scope = ", ".join(sorted(searched or set(run.turned_away)))
            return {"messages": [tool_reply(call, {"instruction": OPEN_SEARCH.format(scope=scope)})],
                    "trace": ["Asked for one search without filters before finishing."], "evidence": moved}
        run.outcome = "cited_answer" if draft.claims else "insufficient_evidence"
        if briefing and run.left_out and not run.sent_back:
            return {**ask_correction(run, call, cited, answer, list(state["evidence"])), "evidence": moved}
    except ValueError as error:
        if second_chance or not run.citation_repairs:
            run.citation_repairs += 1
            run.repair_due = True
            reason = "Invalid answer format." if isinstance(error, ValidationError) else str(error)
            repair = {"error": reason, "available_refs": list(state["evidence"]),
                      "instruction": "Correct the citation and keep supported findings. "
                                     "If only part of the question is supported, report that part and describe the gap."}
            return {"messages": [tool_reply(call, repair)], "trace": ["Requested a citation correction."]}
        run.outcome = "citation_failure"
        answer, cited = "The model could not produce verifiable citations for this answer.", None
    note = "Finish answer."
    if cited and run.left_out:
        note += f" Statements left out for a figure or date their source does not give: {len(run.left_out)}."
    # Graph state holds the cited answer as a plain dict, as runs save it.
    return {"answer": answer, "cited": cited and cited.to_dict(), "trace": [note],
            "evidence": moved if cited else {}}
