import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue


class Diagnosis(BaseModel):
    stage: Literal["index", "retrieval", "reranking", "answer_citation", "evaluation",
                   "healthy", "insufficient_evidence"] = Field(
        description="Best-supported stage for this answer or the grade it received."
    )
    evidence: str = Field(description="Explain the observed issue and cite specific run evidence.")
    possible_causes: list[str] = Field(default_factory=list, description="Unconfirmed explanations, when relevant.")
    missing_evidence: list[str] = Field(default_factory=list, description="Observations needed to resolve uncertainty.")


class Passage(BaseModel):
    """One piece of evidence the research agent saw."""

    # Keep source-specific details such as PDF page numbers and paragraph spans.
    model_config = ConfigDict(extra="allow")

    text: str = Field(description="The passage text shown to the model in this run.")
    passage_id: str | None = Field(default=None, description="The corpus passage ID, if recorded.")
    edition_id: str | None = Field(default=None, description="The report edition ID, if recorded.")
    title: str | None = Field(default=None, description="The title of the source report or article.")
    locator: str | None = Field(
        default=None, description="A location in the source, such as a PDF page or table row."
    )


class RunTrace(BaseModel):
    """The question, answer, and evidence from one research-agent run."""

    run_id: str = Field(description="The ID used to look up this run in the saved traces.")
    question: str = Field(description="The question the research agent received.")
    actual_answer: str = Field(description="The answer the agent returned, including its citations.")
    passages_by_ref: dict[str, Passage] = Field(
        description="Model-visible passages keyed by citation reference, such as P325.1. "
        "Use an empty dictionary when the run recorded no citable passages."
    )
    model_visible_context: list[JsonValue] | None = Field(
        default=None, description="Original collector entries in order, including messages without a citation."
    )
    release_version: JsonValue = Field(default=None, description="Release identifier saved with the run.")
    trigger: JsonValue = Field(default=None, description="Alert or manual reason for investigating the run.")
    model_call_count: int | None = Field(
        default=None, ge=0, description="Total number of model calls reported by the collector, if recorded."
    )
    rerank_model: str | None = Field(default=None, description="Reranker configured for the run.")
    coverage: dict | None = Field(default=None, description="Pre-answer requirements, findings, action and outstanding evidence.")
    rerank_calls: int | None = Field(default=None, ge=0, description="Recorded number of reranker calls.")

    # None means the collector did not record this stage. An empty mapping is a recorded observation.
    index_inventory: dict[str, object] | None = Field(
        default=None, description="The run-time inventory of report editions and their index status."
    )
    searches: dict[str, object] | None = Field(
        default=None, description="Search observations keyed by search ID, including candidate ranks and cutoffs."
    )
    model_calls: dict[str, object] | None = Field(
        default=None, description="Model calls keyed by call ID, with the ordered evidence sent to each call."
    )
    chunks: dict[str, object] | None = Field(
        default=None, description="Chunk observations keyed by source location, including boundaries and excerpts."
    )

    @property
    def citations(self) -> list[str]:
        """References in the answer, in order of first mention."""
        return list(dict.fromkeys(re.findall(r"\[([\w.:-]+)\]", self.actual_answer)))
