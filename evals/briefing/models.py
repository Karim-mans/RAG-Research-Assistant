"""The shape of a test day. docs/evaluation.md says what each part is for."""

from datetime import date
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictBool, ValidationError, model_validator


def _iso_date(text):
    if date.fromisoformat(text).isoformat() != text:
        raise ValueError("not YYYY-MM-DD")
    return text


Text = Annotated[str, Field(pattern=r"\w")]
IsoDate = Annotated[str, AfterValidator(_iso_date)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Fact(_Model):
    fact: Text
    quotes: Annotated[list[Text], Field(min_length=1)]
    reading: Text | None = None  # links fact and quotes where the source writes it another way ("3-3/4")


class _Evidence(_Model):
    publisher: Text
    reporting: Literal["official", "secondary"]
    title: Text
    url: Text
    published_on: IsoDate
    availability: Literal["confirmed", "estimated", "unknown"]
    edit_sign: Text | None = None  # what in the text or the page shows an edit after the day


class HeldEvidence(_Evidence):
    held: Literal[True]
    source: Text
    document_id: Text | None = None  # none when the entry rests on EIA values alone (its `figures`)


class FigureEvidence(_Model):
    """An EIA value a briefing could state the entry from, as the night's list offers it (observed-<series>-<day>)."""
    series_id: Text  # its API series as the list names it (RNGWHHD), or the archive's name for it (NGHHUUS)
    observed_on: IsoDate  # the day the value is for
    kind: Literal["value", "move", "outlook_change"] = "value"


class OutsideEvidence(_Evidence):
    held: Literal[False]
    checked_on: IsoDate


class Entry(_Model):
    id: Text
    topic: Literal["oil", "gas", "electricity", "renewables", "inflation_and_rates"]
    required: StrictBool
    what: Text
    reason: Text
    grading: Text | None = None  # other wordings that are right, and what is wrong
    facts: Annotated[list[Fact], Field(min_length=1)]
    evidence: Annotated[HeldEvidence | OutsideEvidence, Field(discriminator="held")]
    # Other archived documents that hold the same evidence, checked by hand: a briefing that tells the story from one of
    # them has used the entry's evidence (evals/briefing/causes.py).
    same_evidence: list[Text] = []
    # EIA values the story could be told from, instead of or beside the document (evals/briefing/causes.py).
    figures: list[FigureEvidence] = []

    @model_validator(mode="after")
    def _names_its_evidence(self):
        if self.evidence.held and not self.evidence.document_id and not self.figures:
            raise ValueError("held evidence names a document or figures")
        return self


class Outcome(_Model):
    response: Text
    # A leak shows that the run saw something published after the day.
    grade: Literal["pass", "fail", "leak"]


class SourceError(_Model):
    entry: Text
    what: Text
    quote: Text
    outcomes: list[Outcome]


class SourceCorrection(SourceError):
    corrected_on: IsoDate
    # Where the correction is quoted from: a document of the archive, or a page outside it, copied by hand on a day.
    document_id: Text | None = None
    url: Text | None = None
    checked_on: IsoDate | None = None

    @model_validator(mode="after")
    def _one_place(self):
        if (self.document_id is None) == (self.url is None):
            raise ValueError("needs a document_id or a url, not both")
        if (self.url is None) != (self.checked_on is None):
            raise ValueError("a url needs the day it was checked on")
        return self


class Day(_Model):
    cutoff: IsoDate
    kinds: Annotated[list[Literal["supply_shock", "forecast_change", "storage_surprise", "rate_decision",
                                  "inflation_surprise", "crowded", "quiet", "ordinary"]], Field(min_length=1)]
    why: Text
    items: list[Entry]
    quiet_test: Literal["restraint", "empty"] | None = None
    source_corrections: list[SourceCorrection] = []
    source_errors: list[SourceError] = []


# How a problem names the lists inside a day.
PLACES = {"items": "entry", "source_corrections": "correction", "source_errors": "source error"}


def shape_problems(day):
    """Where a day lacks something or holds something not allowed, by position and field and never by value."""
    try:
        Day.model_validate(day)
    except ValidationError as error:
        return [f"{_place(problem['loc'])} is missing or not valid" for problem in error.errors()]
    return []


def _place(location):
    """("items", 1, "facts", 0, "quotes") is ", entry 2: fact 1 quotes"."""
    parts = [part for part, before in zip(location, (None, *location)) if before != "evidence"]  # its shape's tag
    place = ""
    if parts and parts[0] in PLACES and len(parts) > 1:
        place, parts = f", {PLACES[parts[0]]} {parts[1] + 1}", parts[2:]
    path = " ".join(str(part + 1) if isinstance(part, int) else part for part in parts) or "it"
    return f"{place}: {path.replace('facts ', 'fact ')}"
