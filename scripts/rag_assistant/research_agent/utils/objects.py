"""Tool input schemas and the result returned by the research agent."""

from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field


class MonthlyReleases(BaseModel):
    release_family: Literal["consumer_price_index", "short_term_energy_outlook"] | None = Field(default=None, description="Series for BLS/ONS CPI bulletins or EIA Short-Term Energy Outlook editions.")
    title_contains: str | None = Field(default=None, description="Title phrase for other monthly releases or older indexes.")
    months: list[str] = Field(description="One to six reference months as YYYY-MM, e.g. 2024-01.")
    steo_section: Literal["report", "overview", "workbook"] | None = Field(default=None, description="Optional EIA asset. Choose overview for the headline market indicators table or workbook for spreadsheet cells.")


class Search(BaseModel):
    query: str
    source_id: str | None = Field(default=None, description="Publisher ID if known: bls, ons, fed, boe, eia_news, eia_steo, ofgem or clew.")
    monthly_releases: MonthlyReleases | None = Field(default=None, description="Search within each named EIA outlook edition, or read each monthly bulletin opening. Requires a publisher.")


class Read(BaseModel):
    ref: str


class InspectTable(Read):
    focus: str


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
