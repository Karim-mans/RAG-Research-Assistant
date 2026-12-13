"""Callable LangChain tools used by the research graph."""

from dataclasses import replace
from typing import NamedTuple

from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from scripts.retrieval.corpus import SearchFilters, has_reference_months
from scripts.retrieval.keyword import open_keyword_index
from scripts.retrieval.rerank import RerankError
from scripts.retrieval.search import shown_passages
from scripts.security_patterns import has_instruction_override
from scripts.sources.publishers import SOURCE_IDS

from . import evidence
from .citations import cited_answer
from .objects import Finish, Plan, Read, Search, WorkbookCells


class EvidenceResult(NamedTuple):
    event: str
    found: dict | None = None
    message: str | None = None


@tool(args_schema=Search)
def search_articles(config: RunnableConfig, **fields) -> EvidenceResult:
    """Search passages by keywords and meaning, optionally within one publisher or the editions for given months."""
    return search_archive(config, Search(**fields))


# Each part is its own search and counts toward the agent's search budget, so one step or more stays for reading.
MAX_PARTS = 3


@tool("search_articles", args_schema=Plan, description=(
    "Search passages for each part of the question separately. Each part is searched by keywords and meaning, "
    "optionally within one publisher or the editions for given months."))
def plan_searches(parts: list[Search], config: RunnableConfig) -> EvidenceResult:
    return search_parts(config, parts)


def search_parts(config, parts):
    """Run the first step's parts as separate searches, so one part cannot crowd another out of the results."""
    if not parts:
        return EvidenceResult("Search needs at least one part.")
    run = config["configurable"]["research_context"].run
    run.multi_part = len(parts) > 1
    results = []
    for number, part in enumerate(parts[:MAX_PARTS], 1):
        if number > 1:
            run.retrievals += 1  # the search node counted the first part
        results.append(search_archive(config, Search.model_validate(part)))
    found = {ref: source for result in results for ref, source in (result.found or {}).items()}
    notes = [f"Part {n}: {r.message}" for n, r in enumerate(results, 1) if r.message]
    if len(parts) > MAX_PARTS:
        notes.append(f"Only the first {MAX_PARTS} parts were searched.")
    return EvidenceResult(" | ".join(r.event for r in results), found or None, " ".join(notes) or None)


def search_archive(config, request):
    ctx = config["configurable"]["research_context"]
    state = config["configurable"]["research_state"]
    query = request.query.strip()
    if not query:
        return EvidenceResult("Search needs a nonempty query.")
    if has_instruction_override(query):
        return EvidenceResult("Search query declined.")
    filters = ctx.filters or SearchFilters()
    # The schema only offers valid IDs, but one can still arrive through ctx.filters or an old saved call.
    unknown = next((s for s in (request.source_id, filters.source_id) if s and s not in SOURCE_IDS), None)
    if unknown:
        return EvidenceResult("Search needs a different publisher.",
                              message=f"Unknown publisher {unknown!r}. Valid source_id values: {', '.join(SOURCE_IDS)}.")
    if request.source_id:
        if filters.source_id and filters.source_id != request.source_id:
            return EvidenceResult("Requested publisher is outside the active source filter.")
        filters = replace(filters, source_id=request.source_id)
    months = list(dict.fromkeys(request.reference_months))
    if len(months) > 6:
        return EvidenceResult("Search needs at most six reference months.")
    try:
        filters = replace(filters, reference_months=tuple(months))
    except ValueError as error:
        return EvidenceResult("Search needs different parameters.", message=str(error))
    note = None
    if months and ctx.keywords is None:
        # Reference months live in the keyword index's catalog; without it, search dense vectors unfiltered.
        filters = replace(filters, reference_months=())
        note = ("The keyword index is not built, so this searched without reference_months. "
                "Name the period in the query.")
    elif months:
        with open_keyword_index(ctx.keywords) as (_, db):
            tagged = has_reference_months(db, filters.source_id)
        if not tagged:
            # The filter cannot match this publisher, so search it as a whole rather than spend a search on nothing.
            filters = replace(filters, reference_months=())
            note = (f"No editions from {filters.source_id or 'any publisher'} are tagged with a reference month, so this "
                    "searched without reference_months. Name the period in the query.")
    log = ctx.run.searches[f"search-{ctx.run.retrievals}"] = {
        "route": "hybrid", "query": query, "source_id": filters.source_id,
        "requested": request.model_dump(exclude_defaults=True, exclude={"query", "source_id"}),
    }
    question = next((m.content for m in reversed(state["messages"])
                     if isinstance(m, HumanMessage) and isinstance(m.content, str)), "")
    # In a multi-part run the whole question would favour one article for every part, so each part is judged alone.
    with_question = question and question != query and not ctx.run.multi_part
    rank_query = f"{question}\nSearch focus: {query}" if with_question else query
    try:
        shown = shown_passages(ctx.collection, query, ctx.keywords, filters, reranker=ctx.reranker, run=ctx.run,
                               rank_query=rank_query)
    except RerankError as error:
        log.update(error.search_log)
        raise
    log.update(shown.log)
    if shown.missing_months:
        note = " ".join(shown.notes)
        if ctx.run.coverage is not None:
            ctx.run.coverage.setdefault("unavailable_editions", []).extend(
                [filters.source_id, month] for month in shown.missing_months)
    scores = ", ".join(shown.scores.values())
    return EvidenceResult(f"Search → Cohere: {scores}" if scores else "Search → no matches", shown.passages, message=note)


@tool(args_schema=Read)
def read_context(ref: str, config: RunnableConfig) -> EvidenceResult:
    """Read the original paragraphs around a search result ref, or every row of the table a table passage is from."""
    ctx = config["configurable"]["research_context"]
    source = config["configurable"]["research_state"]["evidence"][ref]
    found = {}
    if ref.endswith(("-context", "-table")) or source.get("evidence_type") == "workbook_cells":
        pass
    elif source.get("evidence_type") == "pdf_table":
        found[f"{ref}-table"] = evidence.load_whole_table(ctx.db_path, source)
    else:
        found[f"{ref}-context"] = evidence.load_adjacent_paragraphs(ctx.db_path, source)
    return EvidenceResult(f"read_context for {ref}", found)


@tool(args_schema=WorkbookCells)
def read_workbook_cells(ref: str, sheet: str, ranges: list[str], config: RunnableConfig) -> EvidenceResult:
    """Read up to four A1 ranges on one sheet of the retrieved workbook. Include supporting labels, units, and dates."""
    ctx = config["configurable"]["research_context"]
    source = config["configurable"]["research_state"]["evidence"][ref]
    cells = evidence.load_workbook_range_values(ctx.db_path, source, sheet, ranges)
    return EvidenceResult(f"read_workbook_cells for {ref}", {f"{ref}-cells{ctx.run.retrievals - 1}": cells})


def render_finish(config, draft):
    sources = config["configurable"]["research_state"]["evidence"]
    return draft, cited_answer(draft, sources)


@tool(args_schema=Finish)
def finish_answer(config: RunnableConfig, **fields):
    """Submit cited factual claims, or abstain when evidence is insufficient."""
    return render_finish(config, Finish(**fields))


TOOLS = [search_articles, read_context, read_workbook_cells, finish_answer]
BY_NAME = {item.name: item for item in TOOLS}
# The first step must search, and it searches each part of the question separately.
FIRST_TOOLS = [plan_searches if item is search_articles else item for item in TOOLS]


def executed_calls(call):
    """The searches a tool call ran: a first-step plan becomes one search_articles call per part."""
    if call["name"] == "search_articles" and "parts" in call["args"]:
        return [{"name": "search_articles", "args": part} for part in call["args"]["parts"][:MAX_PARTS]]
    return [{"name": call["name"], "args": call["args"]}]
