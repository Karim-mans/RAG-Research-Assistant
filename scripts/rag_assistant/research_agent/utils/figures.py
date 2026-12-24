"""Checked figures: values read by code from a publisher's own tables or data service, handed in to a run as facts.

Three kinds. A CheckedFigure is a cell of an EIA outlook. An ObservedFigure is a daily or weekly value from EIA's data
API (a spot price, working gas in storage), with the day it is for, its version and the request it was read from. A
ComputedFigure is a change worked out by code from two other figures (such as a week's move), so a model never does
the arithmetic.

An investigation of a forecast change gives the agent the two values being explained with their cells. They come
from the forecast values table, not from search, so they are stated to the model apart from retrieved text and
cited by their own refs (figure-1, figure-2, ...). A claim's quote must still hold the figure's value.
"""

from dataclasses import asdict, dataclass

from scripts.security_patterns import evidence_for_model

# Each claim of a run with checked figures gets one of these, decided only by what the claim cites. It says what is
# cited, never that EIA stated a cause or that the source is evidence for one: code cannot check a reason.
FIGURES_ONLY = "Cites the checked figures only"
THIS_OUTLOOK = "Cites this outlook"
OTHER_SOURCES = "Cites other sources"

FIGURE_TYPE = "checked_figure"
FIGURE_REF = "figure-"

NOTE = """Checked figures. The assistant read these values from the outlook's own tables; they are not search results.
State them as given, cite each by its ref with its value as the quote, and set table_value=true.
{figures}"""
# For a run handed other figures too (a daily briefing's question): the same rule, with where they come from in words.
MIXED_NOTE = """Checked figures. The assistant read these values from the publishers' own tables and data service, or
worked them out by code from such values; they are not search results. State them as given, cite each by its ref with
its value as the quote, and set table_value=true.
{figures}"""


@dataclass(frozen=True)
class CheckedFigure:
    """One value of a forecast values row (scripts.forecasts.steo), with the cell it was read from."""
    series_id: str
    name: str
    unit: str
    edition: str  # YYYY-MM, the STEO edition
    released_on: str  # YYYY-MM-DD, the edition's release date
    target_period: str
    value: float
    kind: str  # history or forecast
    snapshot_id: int
    file_name: str
    sheet: str
    cell: str
    url: str = ""

    @property
    def locator(self):
        return f"{self.file_name}, sheet {self.sheet}, cell {self.cell}"

    def text(self):
        return (f"{self.name} ({self.series_id}) for {self.target_period}: {self.value} {self.unit}, {self.kind} in "
                f"the STEO {self.edition} edition released {self.released_on}; {self.locator}")

    def record(self):
        """Shaped like a passage's record, so the citation check's source entry shows the cell."""
        return {"text": self.text(), "evidence_type": FIGURE_TYPE, "source_id": "eia_steo",
                "reference_period": self.edition, "title": f"STEO {self.edition} edition: {self.name}",
                "published_on": self.released_on, "snapshot_id": self.snapshot_id, "locator": self.locator,
                "canonical_url": self.url}


@dataclass(frozen=True)
class ObservedFigure:
    """One daily or weekly value of EIA's data API, as one version of it was first seen. EIA's replies do not say when
    it published a value, so `first_seen` (when the archive first held this version) is the latest it can have been."""
    series_id: str  # the API's series, as the permissions name it (sources.json)
    name: str
    unit: str
    frequency: str  # daily or weekly
    day: str  # YYYY-MM-DD, the day or week the value is for
    value: float
    version: int  # 1 for the value first seen for this day, 2 once EIA revised it, ...
    first_seen: str  # ISO time
    request: str  # the API request it was read from, without the key
    source_id: str = "eia_api"

    @property
    def locator(self):
        return f"EIA open data API, {self.request}"

    def text(self):
        return (f"{self.name} ({self.series_id}) for {self.day}: {self.value} {self.unit}, a past {self.frequency} value "
                f"(version {self.version}, first seen {self.first_seen[:10]}); {self.locator}")

    def record(self):
        return {"text": self.text(), "evidence_type": FIGURE_TYPE, "source_id": self.source_id,
                "reference_period": self.day, "title": f"EIA data: {self.name}", "published_on": self.first_seen[:10],
                "snapshot_id": None, "locator": self.locator, "canonical_url": ""}


@dataclass(frozen=True)
class ComputedFigure:
    """The difference between two figures, worked out by code: later minus earlier, or as a percentage of the
    earlier. `inputs` are the ids of the figures it comes from, where they are figures of their own."""
    name: str
    unit: str  # the change's unit: the values' own, or %
    value: float
    earlier: str  # what the earlier figure is, in words (a day, an edition)
    later: str
    earlier_value: float
    later_value: float
    input_unit: str
    inputs: tuple[str, ...]
    source_id: str
    # The day its newest input was known (a value first seen, an edition released): a real date for the citation
    # list and any date comparison, never a phrase. None only for figures saved before it existed.
    known_by: str | None = None

    def text(self):
        return (f"{self.name}: {self.value} {self.unit}, worked out by code from {self.earlier_value} {self.input_unit} "
                f"({self.earlier}) to {self.later_value} {self.input_unit} ({self.later})")

    def record(self):
        return {"text": self.text(), "evidence_type": FIGURE_TYPE, "source_id": self.source_id,
                "reference_period": self.later, "title": f"Worked out: {self.name}", "published_on": self.known_by or self.later,
                "snapshot_id": None, "locator": "computed", "canonical_url": ""}


def figure_ref(number):
    return f"{FIGURE_REF}{number}"


def is_figure_ref(ref):
    return ref.startswith(FIGURE_REF)


KINDS = (CheckedFigure, ObservedFigure, ComputedFigure)


def as_figures(figures):
    """Figures from figures or their saved dicts."""
    return [f if isinstance(f, KINDS) else from_saved(f) for f in figures or ()]


def from_saved(saved):
    """A figure from its saved dict, told apart by its fields: a day's version (observed), inputs (worked out by code)
    or else an outlook's cell, the only kind saved before the others existed."""
    if "frequency" in saved:
        return ObservedFigure(**saved)
    if "inputs" in saved:
        return ComputedFigure(**{**saved, "inputs": tuple(saved["inputs"])})
    return CheckedFigure(**saved)


def evidence(figures):
    """{ref: record} for the citation check, shaped like a passage's record so its source entry shows where the figure
    was read."""
    return {figure_ref(n): f.record() for n, f in enumerate(figures, 1)}


def note(figures):
    """The system prompt's block stating the figures, screened like any evidence sent to a model (a figure whose text
    fails the screen is left out)."""
    shown = {ref: evidence_for_model(record) for ref, record in evidence(figures).items()}
    note_text = NOTE if all(isinstance(f, CheckedFigure) for f in figures) else MIXED_NOTE
    return note_text.format(figures="\n".join(f"[{ref}] {view['text']}" for ref, view in shown.items() if view))


def check_cutoff(figures, cutoff):
    """Refuse figures a run with this cutoff (YYYY-MM-DD) must not be given: any figure without a cutoff, since an
    investigation always has one, and figures from an edition released after it."""
    if figures and not cutoff:
        raise ValueError("Checked figures need a cutoff: pass filters with published_through.")
    cells = [f for f in figures if isinstance(f, CheckedFigure)]
    if late := sorted({f.edition for f in cells if f.released_on > cutoff}):
        raise ValueError(f"Checked figures from editions released after the cutoff {cutoff}: {', '.join(late)}")
    # A value's version is known to be out only from when the archive first held it. A change worked out by code
    # carries no date of its own: it is checked through the figures it comes from, which are handed in beside it.
    values = [f for f in figures if isinstance(f, ObservedFigure)]
    if late := sorted({f"{f.series_id} {f.day} v{f.version}" for f in values if f.first_seen[:10] > cutoff}):
        raise ValueError(f"Checked values first seen after the cutoff {cutoff}: {', '.join(late)}")


def saved(figures):
    return [asdict(f) for f in figures] or None


def from_this_outlook(record, editions):
    """True for a checked figure or a passage of one of the outlook editions the figures come from."""
    return record.get("source_id") == "eia_steo" and record.get("reference_period") in editions


def label_claims(cited, evidence_by_ref, figures):
    """The cited answer (a dict) with a label on each claim: FIGURES_ONLY when it cites nothing but checked figures,
    THIS_OUTLOOK when any of its citations is a figure or a passage of an edition the figures come from, OTHER_SOURCES
    otherwise. Decided by refs alone, never by the model, so the same citations always get the same label."""
    editions = {f.edition for f in figures if isinstance(f, CheckedFigure)}

    def label(claim):
        cited_refs = [c["ref"] for c in claim["citations"]]
        if all(is_figure_ref(ref) for ref in cited_refs):
            return FIGURES_ONLY
        return THIS_OUTLOOK if any(from_this_outlook(evidence_by_ref.get(ref, {}), editions) for ref in cited_refs) else OTHER_SOURCES

    return {**cited, "claims": [{**claim, "label": label(claim)} for claim in cited["claims"]]}
