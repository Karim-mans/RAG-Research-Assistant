"""Tool input schemas and the result returned by the research agent."""

from dataclasses import asdict, dataclass, field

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
        "Null unless a gap changes how the visitor should read the answer: a part of the question the evidence does "
        "not answer, a forecast where the question asks for an outcome, or an answer that assumes a place or period "
        "the question does not state. Then say what is missing and why the evidence cannot settle it, such as inputs "
        "the question leaves unspecified or a source that predates a period the question names and that has not been "
        "reported yet, even when a claim already mentions it. For \"now\" or \"latest\", the latest release the archive "
        "holds answers the question: a later month, edition or meeting not yet published is not a gap, unless the "
        "latest release is clearly older than the publisher's usual schedule. Null for a caveat the claims already "
        "make plain, such as that a figure is a forecast or which period or measure it covers. The claims still "
        "report what the evidence does establish. It is printed as the answer's Evidence gap line."))


@dataclass
class CitedAnswer:
    """Verified claims with their evidence gap and sources: the data the answer text is rendered from.

    Kept as plain lists and dicts so a run saves it as JSON and reads it back unchanged.
    """
    # Each {"statement": str, "citations": [{"ref": str, "quote": str}, ...]}, in the order the model gave them.
    claims: list[dict]
    gap: str | None = None
    # ref -> {"title", "date", "snapshot_id", "locator", "url"}, in order of first citation.
    sources: dict[str, dict] = field(default_factory=dict)

    def to_dict(self):
        return asdict(self)

    @property
    def refs(self):
        """Cited refs in order of first mention."""
        return list(dict.fromkeys(c["ref"] for claim in self.claims for c in claim["citations"]))
