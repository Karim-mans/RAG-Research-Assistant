"""Tool input schemas and the result returned by the research agent."""

from dataclasses import dataclass, field
from typing import Literal

from pydantic import BaseModel, Field


class MonthlyReleases(BaseModel):
    release_family: Literal["consumer_price_index", "short_term_energy_outlook"] | None = Field(default=None, description="Series for BLS/ONS CPI bulletins or EIA Short-Term Energy Outlook editions.")
    title_contains: str | None = Field(default=None, description="Title phrase for other monthly releases or older indexes.")
    months: list[str] = Field(description="One to six reference months as YYYY-MM, e.g. 2024-01.")
    steo_section: Literal["report", "overview", "workbook"] | None = Field(default=None, description="Optional EIA asset. Choose overview for the headline market indicators table or workbook for spreadsheet cells.")


class FilingSearch(BaseModel):
    company: str = Field(min_length=1, description="Company named in the question. Use its full name when known.")
    period: str | None = Field(default=None, pattern=r"^\d{4}(Q[1-4])?$",
                               description="Preferred filing period, e.g. 2023 or 2023Q2. A filing can cover several years.")
    statement: Literal["balance", "income", "cash_flow", "segments"] | None = Field(default=None,
                                description="Set when all requested rows come from one statement.")
    line_items: list[str] = Field(default_factory=list, max_length=6,
                                  description="One label per needed input, such as net income or purchases of equipment. Leave empty for narrative questions.")


class Search(BaseModel):
    query: str
    source_id: str | None = Field(default=None, description="Publisher ID if known: bls, ons, fed, boe, eia_news, eia_steo, ofgem, clew, or company_filings for corporate financial reports.")
    monthly_releases: MonthlyReleases | None = Field(default=None, description="Search within each named EIA outlook edition, or read each monthly bulletin opening. Requires a publisher.")
    filing: FilingSearch | None = Field(default=None, description="Use for questions about a company's financial reports. Scopes passages and searches verified statement rows.")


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
