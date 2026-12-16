"""The investigator's diagnosis and the run observations its tools return."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue


class Diagnosis(BaseModel):
    stage: Literal["retrieval", "reranking", "answer_citation", "evaluation",
                   "healthy", "insufficient_evidence"] = Field(
        description="Best-supported stage for this answer or the grade it received."
    )
    evidence: str = Field(description="Explain the observed issue and cite specific run evidence.")
    possible_causes: list[str] = Field(default_factory=list, description="Unconfirmed explanations, when relevant.")
    missing_evidence: list[str] = Field(default_factory=list, description="Observations needed to resolve uncertainty.")
    retry_hint: str | None = Field(
        default=None,
        description="Only for retrieval or answer_citation: one sentence telling the research agent where to look "
        "or what to re-read on a second attempt. Never state the expected answer, its figures or the grading reference.",
    )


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
    as_of: str | None = Field(default=None, description="The date the agent was told was today (YYYY-MM-DD), which "
                              "sets what 'latest' or 'this winter' meant. None for runs saved before it was recorded.")
    cutoff: str | None = Field(default=None, description="The last publication date (YYYY-MM-DD) the run could search. "
                               "Archive lookups keep to it. None when the run had no cutoff.")
    cited: dict | None = Field(default=None, description="The answer's claims, refs, quotes, evidence gap and sources.")
    passages_by_ref: dict[str, Passage] = Field(
        description="Model-visible passages keyed by citation reference, such as P325.1. "
        "Use an empty dictionary when the run recorded no citable passages."
    )
    model_visible_context: list[JsonValue] | None = Field(
        default=None, description="Original collector entries in order, including messages without a citation."
    )
    model_call_count: int | None = Field(
        default=None, ge=0, description="Total number of model calls reported by the collector, if recorded."
    )
    rerank_model: str | None = Field(default=None, description="Reranker configured for the run.")
    rerank_calls: int | None = Field(default=None, ge=0, description="Recorded number of reranker calls.")

    tool_calls: list[dict] | None = Field(
        default=None, description="The tools the research agent called, in order, with their screened arguments."
    )

    # None means the collector did not record this stage. An empty mapping is a recorded observation.
    searches: dict[str, object] | None = Field(
        default=None, description="Search observations keyed by search ID, including candidate ranks and cutoffs."
    )
    model_calls: dict[str, object] | None = Field(
        default=None, description="Model calls keyed by call ID, with the ordered evidence sent to each call."
    )

    @classmethod
    def from_saved_run(cls, saved) -> "RunTrace":
        """The investigator's view of a saved run, under the names its tools have always returned."""
        if not isinstance(saved.context, list):
            raise ValueError("The saved context must be a list.")
        if saved.tool_calls is not None and not isinstance(saved.tool_calls, list):
            raise ValueError("The saved tool_calls must be a list.")
        if saved.searches is not None and not isinstance(saved.searches, dict):
            raise ValueError("The saved searches must be a JSON object.")
        count, calls = None, None
        if isinstance(saved.model_calls, dict):
            calls = saved.model_calls
        elif saved.model_calls is not None:
            if type(saved.model_calls) is not int or saved.model_calls < 0:
                raise ValueError("The saved model_calls must be a nonnegative integer or a JSON object.")
            count = saved.model_calls
        if isinstance(saved.model_contexts, dict):
            calls = saved.model_contexts
        return cls(run_id=saved.run_id, question=saved.question, actual_answer=saved.actual_answer, as_of=saved.as_of,
                   cutoff=saved.cutoff,
                   cited=saved.cited, passages_by_ref=saved.passages(), model_visible_context=saved.context, model_call_count=count,
                   rerank_model=saved.rerank_model, rerank_calls=saved.rerank_calls, tool_calls=saved.tool_calls,
                   searches=saved.searches, model_calls=calls)

    @property
    def citations(self) -> list[str]:
        """References the answer's claims cite, in order of first mention."""
        # Imported here: the research agent's citations module is heavy, and only this property needs it.
        from scripts.rag_assistant.research_agent.utils.citations import cited_parts

        cited = cited_parts({"cited": self.cited, "actual_answer": self.actual_answer})
        return cited.refs if cited else []
