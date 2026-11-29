"""Callable LangChain tools used by the research graph."""

from dataclasses import replace
from typing import NamedTuple

from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from scripts.retrieval.corpus import SearchFilters, has_reference_months
from scripts.retrieval.keyword import open_keyword_index
from scripts.security_patterns import has_instruction_override

from . import evidence
from .citations import cited_answer
from .objects import Finish, Read, Search, WorkbookCells


class EvidenceResult(NamedTuple):
    event: str
    found: dict | None = None
    message: str | None = None


@tool(args_schema=Search)
def search_articles(config: RunnableConfig, **fields) -> EvidenceResult:
    """Search passages by keywords and meaning, optionally within one publisher or the editions for given months."""
    return search_archive(config, Search(**fields))


def search_archive(config, request):
    ctx = config["configurable"]["research_context"]
    state = config["configurable"]["research_state"]
    query = request.query.strip()
    if not query:
        return EvidenceResult("Search needs a nonempty query.")
    if has_instruction_override(query):
        return EvidenceResult("Search query declined.")
    filters = ctx.filters or SearchFilters()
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
    ctx.run.searches[f"search-{ctx.run.retrievals}"] = {
        "route": "hybrid", "query": query, "source_id": filters.source_id,
        "requested": request.model_dump(exclude_defaults=True, exclude={"query", "source_id"}),
    }
    question = next((m.content for m in reversed(state["messages"])
                     if isinstance(m, HumanMessage) and isinstance(m.content, str)), "")
    rank_query = f"{question}\nSearch focus: {query}" if question and question != query else query
    found, scores, missing = evidence.search_evidence(ctx.collection, query, ctx.keywords, filters, run=ctx.run,
                                                      rank_query=rank_query)
    if missing:
        publisher = f" from {filters.source_id}" if filters.source_id else ""
        note = ", ".join(f"{month}: no indexed edition{publisher} reports on this month" for month in missing)
        if ctx.run.coverage is not None:
            ctx.run.coverage.setdefault("unavailable_editions", []).extend([filters.source_id, m] for m in missing)
    return EvidenceResult(f"Search → Cohere: {scores}" if scores else "Search → no matches", found, message=note)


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
