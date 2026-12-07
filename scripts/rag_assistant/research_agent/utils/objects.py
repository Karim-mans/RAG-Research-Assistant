"""Tool input schemas and the result returned by the research agent."""

from dataclasses import dataclass, field

from typing import Literal

from pydantic import BaseModel, Field

from scripts.sources.publishers import SOURCE_IDS, source_id_help


class Search(BaseModel):
    query: str
    # A Literal puts the valid IDs in the tool schema as an enum, so the model cannot invent one.
    source_id: Literal[SOURCE_IDS] | None = Field(default=None, description=source_id_help())
    reference_months: list[str] = Field(default_factory=list, description=(
        "For named editions of a recurring release, one to six months as YYYY-MM: the month an edition reports on, "
        "such as the month of a CPI bulletin, of an outlook edition or of a policy meeting. Each month is searched separately, so one "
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
    limitation: str | None = Field(description=(
        "Null when the answer is complete. Otherwise the part left unanswered: what is missing and why the evidence "
        "cannot settle it, such as inputs the question leaves unspecified or a source that predates the outcome "
        "asked about. The claims still report what the evidence does establish. It is printed as the answer's "
        "Evidence gap line."))


@dataclass
class ResearchAnswer:
    model: str
    answer: str
    trace: list[str]
    run_id: str | None = None
    # Every tool call the graph executed, in order, with its screened arguments.
    tool_calls: list[dict] = field(default_factory=list)
