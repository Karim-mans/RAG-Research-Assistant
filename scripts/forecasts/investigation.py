"""An investigation of one forecast change: the prepared question, the two checked figures and the date cutoff.

A change is named by its identifiers, never by free text: a series, a target period, its kind and two editions. A
revision, realisation or correction compares two consecutive editions (scripts.forecasts.changes); a forecast error
compares a forecast with the outcome an edition recorded (scripts.forecasts.accuracy). Both values are read from the
forecast values table with their cells and handed to the research agent as checked figures.

The cutoff is the release date of the newer edition, which for an error is the outcome's edition: the run may use no
document published after it, so it cannot explain the change with hindsight. Plain lookups, no model.
"""

from dataclasses import astuple, dataclass
from datetime import date

from scripts.rag_assistant.research_agent.utils.figures import CheckedFigure, as_figures

from .changes import kind_of_change, previous_editions, read_value
from .files import counts_as_change
from .outcomes import outcomes
from .series import SERIES
from .steo import NAMES, is_estimate, one_per_edition, registered_workbooks

KINDS = ("revision", "realisation", "correction", "forecast_error")

# The prepared question for each kind; the figures are named with their editions and release dates.
QUESTIONS = {
    "revision": "Why did EIA revise its {new_word} of {name} for {period} from {old} in the {old_edition} to {new} in "
                "the {new_edition}?",
    "realisation": "Why was {name} for {period} recorded as {new} in the {new_edition}, when the {old_edition} had "
                   "{old_verb} {old}?",
    "correction": "Why did EIA change the recorded {name} for {period} from {old} in the {old_edition} to {new} in "
                  "the {new_edition}?",
    "forecast_error": "Why did the {old_edition} forecast {name} for {period} at {old}, when the outcome recorded in the "
             "{new_edition} was {new}?",
}
SHORT_NAMES = {s.code: s.short for s in SERIES}
CUTOFF = " Use only documents published on or before {cutoff}."


class NotInvestigable(ValueError):
    """The identifiers name no change the forecast values table holds, or one whose older figure would come after
    the cutoff."""


@dataclass(frozen=True)
class Change:
    series_id: str
    target_period: str  # YYYY-MM
    kind: str  # revision, realisation, correction or forecast_error
    from_edition: str  # the older edition; for a forecast error, the forecast's
    to_edition: str  # the newer edition; for a forecast error, the outcome's

    @property
    def key(self):
        """The change's identity, the same for every request naming it."""
        return ":".join(astuple(self))


@dataclass(frozen=True)
class Investigation:
    change: Change
    question: str
    figures: tuple[CheckedFigure, ...]
    cutoff: str  # YYYY-MM-DD

    def follow_up(self, question):
        old, new = self.figures
        context = (f"{old.name} for {month_words(old.target_period)}, comparing the {kind_word(old)} in the "
                   f"{edition_words(old)} with the {kind_word(new)} in the {edition_words(new)}.")
        return context + CUTOFF.format(cutoff=day_words(self.cutoff)) + " " + question


def kind_word(figure):
    return "estimate" if is_estimate(figure.kind, figure.edition, figure.target_period) else figure.kind


def titles(question, figures, cutoff):
    """(title, the title of the change it follows up or None) for a run's question as pages show it. An investigation
    is titled by its change and a follow-up by the visitor's own words, which come after the cutoff sentence; any other
    question is its own title. Read from what a saved run already holds, so runs saved before have titles too."""
    _, stated, typed = question.partition(CUTOFF.format(cutoff=day_words(cutoff))) if cutoff else (question, "", "")
    if not stated or len(figures or ()) != 2:
        return question, None
    change = change_title(*as_figures(figures))
    return (typed.strip(), change) if typed.strip() else (change, None)


def change_title(old, new):
    """The question a change raises, in a line. A forecast that came true reads the same for a realisation and a
    forecast error, since both compare a forecast with what was recorded."""
    subject = f"{month_words(old.target_period)} {SHORT_NAMES.get(old.series_id, old.name)}"
    if old.kind == "forecast" and new.kind == "history":
        verb = "match" if old.value == new.value else "differ from"
        return f"Why did {subject} {verb} the {month_words(old.edition)} {kind_word(old)}?"
    first, second = month_words(old.edition), month_words(new.edition)
    if old.edition[:4] == new.edition[:4]:
        first = first.split()[0]  # "March and April 2026"
    if new.kind == "history":
        return f"Why was the recorded {subject} figure corrected between the {first} and {second} outlooks?"
    return f"Why did the {subject} {kind_word(new)} change between the {first} and {second} outlooks?"


def month_words(period):
    return f"{NAMES[int(period[5:]) - 1]} {period[:4]}"


def day_words(day):
    day = date.fromisoformat(day)
    return f"{day.day} {NAMES[day.month - 1]} {day.year}"


def edition_words(figure):
    return f"{month_words(figure.edition)} Short-Term Energy Outlook (released {day_words(figure.released_on)})"


def prepare(db, change: Change) -> Investigation:
    """The investigation of a change, read from the forecast values table. Raises NotInvestigable when the table holds
    no such change: an unknown series or edition, editions that are not consecutive, a kind that does not match what
    the two editions recorded, an error measured against an edition that is not the period's outcome, or an older
    edition released after the newer one (its figure would come after the cutoff)."""
    series = {s.code: s for s in SERIES}.get(change.series_id)
    if series is None or change.kind not in KINDS:
        raise NotInvestigable(f"No tracked series {change.series_id!r} or change kind {change.kind!r}.")
    # Two primary-key lookups: a request never reads the whole forecast values table.
    cells = [read_value(db, change.series_id, edition, change.target_period)
             for edition in (change.from_edition, change.to_edition)]
    if None in cells:
        raise NotInvestigable(f"The archive has no {change.series_id} value for {change.target_period} in both the "
                            f"{change.from_edition} and {change.to_edition} editions.")
    old, new = cells
    if change.kind == "forecast_error":
        check_error(db, change, old)
    else:
        check_change(db, change, old, new)
    released = {w["edition"]: w for w in one_per_edition(registered_workbooks(db))}
    figures = tuple(CheckedFigure(series_id=series.code, name=series.label, unit=series.unit, edition=edition,
                                  released_on=released[edition]["released_on"], target_period=change.target_period,
                                  value=cell["value"], kind=cell["kind"], snapshot_id=cell["snapshot_id"],
                                  file_name=cell["file_name"], sheet=cell["sheet"], cell=cell["cell"],
                                  url=released[edition]["url"])
                    for edition, cell in zip((change.from_edition, change.to_edition), cells))
    cutoff = figures[1].released_on
    if figures[0].released_on > cutoff:
        raise NotInvestigable(f"The {change.from_edition} edition was released after the {change.to_edition} edition.")
    question = QUESTIONS[change.kind].format(
        name=series.label, period=month_words(change.target_period), old=f"{old['value']} {series.unit}",
        new=f"{new['value']} {series.unit}", old_edition=edition_words(figures[0]),
        new_edition=edition_words(figures[1]), new_word=kind_word(figures[1]),
        old_verb="estimated" if kind_word(figures[0]) == "estimate" else "forecast")
    return Investigation(change, question + CUTOFF.format(cutoff=day_words(cutoff)), figures, cutoff)


def check_change(db, change, old, new):
    if previous_editions(db).get(change.to_edition) != change.from_edition:
        raise NotInvestigable(f"The {change.from_edition} and {change.to_edition} editions are not consecutive.")
    try:
        kind = kind_of_change(old, new)
    except ValueError as error:  # a month recorded as history that a later edition forecasts again
        raise NotInvestigable(str(error)) from error
    if kind != change.kind:
        raise NotInvestigable(f"{change.series_id} for {change.target_period} from {change.from_edition} to "
                            f"{change.to_edition} is not a {change.kind}.")
    check_beyond_rounding(change, old, new)


def check_beyond_rounding(change, old, new):
    """The forecast files' rule (scripts.forecasts.files): a revision or correction no bigger than a rounding
    difference is no change, so there is nothing to explain; a realisation counts whatever its size, zero included."""
    if not counts_as_change({"kind": change.kind, "size": new["value"] - old["value"], "from": old, "to": new}):
        raise NotInvestigable(f"{change.series_id} for {change.target_period} is unchanged (up to rounding) from the "
                              f"{change.from_edition} to the {change.to_edition} edition.")


def check_error(db, change, forecast):
    """A forecast error compares a forecast with the period's latest or first-reported outcome (the Explorer shows
    both)."""
    if forecast["kind"] != "forecast":
        raise NotInvestigable(f"The {change.from_edition} edition records {change.target_period} as history.")
    if is_estimate(forecast["kind"], change.from_edition, change.target_period):
        raise NotInvestigable(f"The {change.from_edition} edition estimates {change.target_period}, a month already over.")
    outcome = next(iter(outcomes(db, change.series_id, change.target_period)), None)
    if outcome is None:
        raise NotInvestigable(f"The {change.to_edition} edition does not give the outcome for {change.target_period}.")
    if change.to_edition not in {outcome["latest"]["edition"], outcome["first_reported"]["edition"]}:
        # Usually a night that collected a newer edition but has not yet published it on the site: the outcome the
        # page shows is no longer the archive's latest.
        raise NotInvestigable(f"The outcome for {change.target_period} has been updated by a newer edition whose "
                              "figures are not yet published on this site. Please try again after the next update.")
