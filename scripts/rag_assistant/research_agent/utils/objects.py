"""Tool input schemas and the result returned by the research agent."""

from dataclasses import dataclass, field

from pydantic import BaseModel, Field


class Search(BaseModel):
    query: str
    source_id: str | None = Field(default=None, description="Publisher ID if known: bls, ons, fed, boe, eia_news, eia_steo, ofgem or clew.")
    reference_months: list[str] = Field(default_factory=list, description=(
        "For named editions of a recurring release, one to six months as YYYY-MM: the month an edition reports on, "
        "such as the month of a CPI bulletin or of an outlook edition. Each month is searched separately, so one "
        "search covers every listed month."))


class Plan(BaseModel):
    parts: list[Search] = Field(description=(
        "The first search, split into the question's parts: one search per period, place, publisher, measure, "
        "document, or forecast and its outcome, each with a query that describes only that part. A single "
        "lookup is one part. At most three parts; months of one release belong in one part's reference_months."))


class Read(BaseModel):
    ref: str


class WorkbookCells(Read):
    sheet: str
    ranges: list[str]


class Citation(BaseModel):
    ref: str
    quote: str
    table_value: bool = False


class Claim(Citation):
    statement: str
    additional_sources: list[Citation] = Field(default_factory=list, description="Other refs and exact quotes needed to support this statement, including the other side of a comparison.")


class Finish(BaseModel):
    claims: list[Claim]
    limitation: str | None


@dataclass
class ResearchAnswer:
    model: str
    answer: str
    trace: list[str]
    run_id: str | None = None
    # Every tool call the graph executed, in order, with its screened arguments.
    tool_calls: list[dict] = field(default_factory=list)
