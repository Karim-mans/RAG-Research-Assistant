"""Callable LangChain tools used by the research graph."""

from dataclasses import replace
from typing import NamedTuple

from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from scripts.retrieval.corpus import SearchFilters
from scripts.security_patterns import has_instruction_override

from . import evidence
from .citations import cited_answer
from .objects import Finish, InspectTable, Read, Search, WorkbookCells


class EvidenceResult(NamedTuple):
    event: str
    found: dict | None = None
    message: str | None = None


@tool(args_schema=Search)
def search_articles(config: RunnableConfig, **fields) -> EvidenceResult:
    """Search passages by keywords and meaning. Use monthly_releases for named editions, including EIA outlook reports and workbooks."""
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
    route = "filing" if request.filing else "monthly_releases" if request.monthly_releases else "hybrid"
    ctx.run.searches[f"search-{ctx.run.retrievals}"] = {
        "route": route, "query": query, "source_id": filters.source_id,
        "requested": request.model_dump(exclude_none=True, exclude={"query", "source_id"}),
    }
    question = next((m.content for m in reversed(state["messages"])
                     if isinstance(m, HumanMessage) and isinstance(m.content, str)), "")
    rank_query = f"{question}\nSearch focus: {query}" if question and question != query else query
    if request.filing:
        if filters.source_id not in (None, "company_filings") or request.monthly_releases:
            return EvidenceResult("Choose a company filing under the active publisher filter.")
        found, message = evidence.search_filing(ctx, replace(filters, source_id="company_filings"), request.filing,
                                            query, question, rank_query=rank_query)
        return EvidenceResult("Filing search → " + (("Cohere: " + ", ".join(found)) if found else "no matches"),
                               found, message=message)
    if request.monthly_releases:
        try:
            found, gaps = evidence.search_monthly_releases(
                ctx, filters, request.monthly_releases, query, rank_query=rank_query
            )
        except ValueError as error:
            return EvidenceResult("Monthly release lookup needs different parameters.", message=str(error))
        if ctx.run.coverage is not None and gaps:
            absent = ctx.run.coverage.setdefault("unavailable_editions", [])
            for month in request.monthly_releases.months:
                if f"{month}: no matching title or edition" in gaps and request.monthly_releases.release_family == "consumer_price_index":
                    absent.append([filters.source_id, month])
        event = "Monthly release search → " + (("Cohere: " + ", ".join(found)) if found else "no matches")
        return EvidenceResult(event, found, message=gaps)

    found, scores = evidence.search_evidence(ctx.collection, query, ctx.keywords, filters, run=ctx.run, rank_query=rank_query)
    return EvidenceResult(f"Search → Cohere: {scores}" if scores else "Search → no matches", found)


@tool(args_schema=Read)
def read_context(ref: str, config: RunnableConfig) -> EvidenceResult:
    """Read the adjacent original paragraphs for a search result ref."""
    ctx = config["configurable"]["research_context"]
    source = config["configurable"]["research_state"]["evidence"][ref]
    found = {}
    if source.get("evidence_type") not in {"pdf_table", "unverified", "workbook_cells"} and not ref.endswith("-context"):
        found[f"{ref}-context"] = evidence.load_adjacent_paragraphs(ctx.db_path, source)
    return EvidenceResult(f"read_context for {ref}", found)


@tool(args_schema=InspectTable)
def inspect_pdf_table(ref: str, focus: str, config: RunnableConfig) -> EvidenceResult:
    """Retrieve the extracted table rows on the PDF page of this ref. Use row labels and period as focus."""
    ctx = config["configurable"]["research_context"]
    source = config["configurable"]["research_state"]["evidence"][ref]
    rows = evidence.load_pdf_table_rows(ctx.db_path, source, focus, ref, limit=20)
    verified = {key: row for key, row in rows.items() if row["evidence_type"] == "pdf_table"}
    found = evidence.rank_evidence(focus, verified, run=ctx.run)
    event = f"inspect_pdf_table for {ref}"
    if found:
        event += " → Cohere: " + ", ".join(found)
    found.update((key, row) for key, row in rows.items() if row["evidence_type"] == "unverified")
    return EvidenceResult(event, found)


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


TOOLS = [search_articles, read_context, inspect_pdf_table, read_workbook_cells, finish_answer]
BY_NAME = {item.name: item for item in TOOLS}
