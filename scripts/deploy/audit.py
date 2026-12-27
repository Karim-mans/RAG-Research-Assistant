"""Check what a visitor can fetch from the public folder against what may be there. Reads files only; changes nothing.

    python -m scripts.deploy audit --root DIR --public DIR [--private DIR]

Three rules, each a problem line naming the file:

- Every file belongs to a feature listed in FEATURES, as deploy/Caddyfile answers it. Names that begin with a dot are a
  copy still being written or removed (scripts/deploy/publish.py); no address reaches them, so they are not counted.
- Every series whose values a file holds has an entry in the registry and may be shown now. In a publication its
  series.json must give it a credit; the news meter carries its own.
- Nothing private is in any file: a trial briefing, an event Karim did not approve as it stands, a named forecaster's
  row, a document of a publisher kept off the public index (the Bank of England's minutes and summaries: `boe`), or a
  key. A key is found by its form, by a field named like one, or by the value of a key the environment holds. A trial
  is looked for only with the private store named, by its drafts' sentences and claims. A link to a Bank of England
  page is no document: Bank Rate's own figures link to its decisions.

No line holds a key: one is replaced by what it is, and a name the check did not expect (a file, publisher, series,
event, forecast row or field) is cut when long. A folder that is not there, or not the app's, fails rather than passing
with nothing found.
"""

from dataclasses import dataclass
from functools import partial
import json
import os
from pathlib import Path
import re

from scripts.briefing import published
from scripts.dated_events.events_file import FILE as EVENTS
from scripts.dated_events.review import read_reviewed
from scripts.forecasts import SERIES
from scripts.forecasts.file_format import OBSERVATION_FILES
from scripts.ingestion.collectors import hmt_forecasts
from scripts.ingestion.collectors.eia_api import FEEDS
from scripts.headlines import strip
from scripts.news_attention import meter
from scripts.sources.permissions import permissions
from scripts.sources.registry import REGISTRY, public_publishers, sources

from . import bundle
from .permitted import ECONOMY, EVENT_FIELDS, FORECASTERS, NOTICES, may_quote
from .publish import DATES, FORECASTS, HEADLINES, NEWS, POINTER, STATUS

PAUSED = "paused"  # left by deploy/aws/server/daily.sh while the run has stopped the API
REPORT = re.compile(r"report_[0-9]{4}_(0[1-9]|1[0-2])\.json")
# Each feature and the files it is shown from: names inside a publication (forecasts/<version>/<name>), or paths in
# the public folder.
FEATURES = {
    "Forecast Explorer": {"names": {"index.json", *(f"{s.code}.json" for s in SERIES), *OBSERVATION_FILES},
                          "name_pattern": REPORT},
    "Latest changes": {"names": {"cards.json", "documents.json", NEWS}},
    "Economy pages": {"names": set(ECONOMY)},
    "Compare forecasters": {"names": {FORECASTERS}},
    "Forecast replay events": {"names": {EVENTS}},
    "Section dates and credits": {"names": {DATES, NOTICES}},
    "The pointer to the current publication": {"paths": {f"{FORECASTS}/{POINTER}"}},
    "Section status": {"paths": {STATUS}},
    "Headlines from other outlets": {"paths": {HEADLINES}},
    "News meter": {"paths": {meter.FILE}},
    "Paused notice": {"paths": {PAUSED}},
    "Daily briefings": {"paths": {f"{published.STORE}/{published.LIST}"},
                        "path_pattern": re.compile(rf"{published.STORE}/({published.DAY_NAME.pattern}|"
                                                   rf"{published.VERSION_NAME.pattern})")},
}
PUBLICATION = re.compile(r"[A-Za-z0-9-]+-[0-9a-f]{12}")
HMT_ROWS = {"period", *hmt_forecasts.STATISTICS.values()}  # all a forecasts target may hold
KEY_FORMS = re.compile(r"\bsk-[A-Za-z0-9_-]{20,}|\b(?:AKIA|ASIA)[0-9A-Z]{16}\b|-----BEGIN [A-Z ]*PRIVATE KEY-----"
                       r"|\bgh[pousr]_[A-Za-z0-9]{30,}|\bxox[abprs]-[A-Za-z0-9-]{10,}|\bAIza[0-9A-Za-z_-]{35}")
KEY_FIELD = re.compile(r"(api_?key|secret|password|token|credential)", re.IGNORECASE)
KEY_NAME = re.compile(r"(KEY|PASSWORD|TOKEN|SECRET)$")
SHORT = 20  # an unknown name longer than this is cut, as it may be private text or a key of a form not known
# A briefing's figure id as scripts/briefing/what_is_new.py makes it, printed whole: its kind, a series and a day.
FIGURE_ID = re.compile(r"(observed|change|outlook)(-[A-Za-z0-9_]+)*-[0-9]{4}-[0-9]{2}(-[A-Za-z0-9_]+)*")


def problems(public, root, *, private=None, registry=REGISTRY, approved=None):
    """Everything wrong with the public folder, one line each; none if it passes. `private` is the private briefing
    store beside the archive, whose trials are looked for; `approved` is for tests (default: reviewed.json)."""
    if wrong := _wrong_folders(public, root, private):
        return wrong
    public, allowed = Path(public), permissions(root, registry)
    approved = {e["id"]: e for e in (read_reviewed()["approved"] if approved is None else approved)}
    trials, unread = _trial_texts(root, private)
    secrets = {name: value for name, value in os.environ.items() if KEY_NAME.search(name) and len(value) >= 8}
    name = partial(_named, secrets=secrets)
    decisions = _decisions(root, allowed, registry)
    # A trial that cannot be read could be in any file, so the folder cannot pass.
    found = [f"--private {private}: drafts/{draft} cannot be read, so its trial was not looked for" for draft in unread]
    if not (public / FORECASTS / POINTER).is_file():
        # An empty folder, say the image's own /srv/public in a container started without the mount, finds nothing.
        found.append(f"{FORECASTS}/{POINTER}: is missing, so no publication is served")
    for path in public_files(public):
        where = path.relative_to(public).as_posix()
        if _feature(where) is None:
            found.append(f"{_unlisted(where, name)}: belongs to no listed feature")
            continue
        raw = path.read_text(encoding="utf-8", errors="replace")
        try:
            content = json.loads(raw) if where != PAUSED else None
        except ValueError:
            found.append(f"{where}: cannot be read")
            continue
        found += [f"{where}: {problem}" for problem in _file_problems(where, path, raw, content, approved, trials,
                                                                         registry, allowed, decisions, secrets, name)]
    # A known name can still hold a key: no line is printed with one.
    return [_hide_keys(line, secrets) for line in found]


def public_files(public):
    """The files a visitor can fetch, in order. Names that begin with a dot are not counted (see the notes above)."""
    public = Path(public)
    return sorted(p for p in public.rglob("*") if p.is_file() and not _hidden(p.relative_to(public)))


def _file_problems(where, path, raw, content, approved, trials, registry, allowed, decisions, secrets, name):
    """The problems of one file. Every public file is a JSON object; one of another shape somewhere inside gets a line,
    and the other files are still checked. The key rule reads the raw text, so it runs whatever the shape."""
    keys = _keys(raw, content, secrets, name)
    if where != PAUSED and not isinstance(content, dict):
        return ["is not a JSON object", *keys]
    try:
        return [*_series_problems(where, path, content, allowed, name),
                *_private(where, raw if content is None else content, approved, trials, registry, name),
                *_switched_off(where, content, decisions, name), *keys]
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        return [f"has a part of a shape the check does not know ({type(error).__name__}), so it was not fully checked",
                *keys]


@dataclass(frozen=True)
class Decisions:
    """What Karim's saved decisions take off the site, read as the publish step reads them."""
    outlets: frozenset  # the headline strip's outlets switched on
    known_outlets: frozenset
    quote: bool  # while any series may not be quoted, the strip is empty (strip.publish)
    meter: bool
    withdrawn: frozenset  # the days whose stored briefing is withdrawn: every public version shows only the notice


def _decisions(root, allowed, registry):
    return Decisions(frozenset(strip.switched_on(root)), frozenset(strip.outlets(registry)), may_quote(allowed),
                     meter.switched_on(root),
                     frozenset(record["date"] for record in published.stored(root) if record.get("withdrawn")))


def _switched_off(where, content, decisions, name):
    """Anything still public that a decision took down: the publish step does it, and this catches one that did not."""
    found = []
    if where == HEADLINES:
        shown = [each.get("id") for each in content.get("outlets") or ()]
        if shown and not decisions.quote:
            found.append("shows headlines while a series may not be quoted")
        found += [f"shows {outlet if outlet in decisions.known_outlets else name(str(outlet))}, whose headlines are "
                  "switched off" for outlet in shown if outlet not in decisions.outlets]
    elif where == meter.FILE and content.get("topics") and not decisions.meter:
        found.append("shows the news meter, which is switched off")
    elif where.startswith(f"{published.STORE}/") and where.split("/")[-1][:10] in decisions.withdrawn \
            and (content.get("items") or content.get("documents")):
        found.append("shows the text of a briefing that was withdrawn")
    return found


def _unlisted(where, name):
    """An unlisted file's path, safe to print: the public folder's own folders and a publication's name whole."""
    known = {FORECASTS, published.STORE}
    return "/".join(part if part in known or PUBLICATION.fullmatch(part) else name(part) for part in where.split("/"))


def _named(text, secrets):
    """A name the check did not expect (a file, publisher, series, event, row or field), safe to print: a key in it
    replaced, else cut when long. Known names are printed whole by the callers."""
    hidden = _hide_keys(text, secrets)
    if hidden != text or len(text) <= SHORT:
        return hidden
    return f"{text[:8]}… ({len(text)} characters)"


def _hide_keys(text, secrets):
    for key, value in sorted(secrets.items()):
        text = text.replace(value, f"[the value of {key}]")
    return KEY_FORMS.sub("[a key]", text)


def _wrong_folders(public, root, private):
    """A mistyped folder finds no file, no switched-off series and no trial, so it would pass: it fails instead."""
    named = {"public": public, "root": root, "private": private}
    found = [f"--{name} {folder}: is not a folder" for name, folder in named.items()
             if folder is not None and not Path(folder).is_dir()]
    if found:
        return found
    if not bundle.status(root)["current"]:
        found.append(f"--root {root}: has no current bundle, so it is not the app's folder")
    if private is not None and not (Path(private) / "drafts").is_dir():
        found.append(f"--private {private}: has no drafts folder, so no trial could be looked for")
    return found


def _hidden(relative):
    return any(part.startswith(".") for part in relative.parts)


def _feature(where):
    """The feature a file in the public folder belongs to, or None."""
    parts = where.split("/")
    # A publication's file, named after its bundle and content (publish._put), or one of a release from before there
    # were versions, kept loose (publish._permit_loose).
    in_publication = parts[0] == FORECASTS and where != f"{FORECASTS}/{POINTER}" and \
        (len(parts) == 2 or len(parts) == 3 and PUBLICATION.fullmatch(parts[1]))
    for feature, files in FEATURES.items():
        if in_publication and (parts[-1] in files.get("names", ()) or
                               ("name_pattern" in files and files["name_pattern"].fullmatch(parts[-1]))):
            return feature
        if where in files.get("paths", ()) or ("path_pattern" in files and files["path_pattern"].fullmatch(where)):
            return feature
    return None


def _series_problems(where, path, content, allowed, name):
    held = _series_in(where, content, allowed)
    if not held:
        return []
    credits = {}
    if where.startswith(f"{FORECASTS}/"):
        try:
            notices = json.loads((path.parent / NOTICES).read_text(encoding="utf-8"))["series"]
            credits = {n["id"]: n["credit"] for n in notices if n.get("shown")}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):  # no credits, so each series gets a line
            pass
    elif where.startswith(f"{published.STORE}/"):  # a briefing's figures are credited by the registry's line
        credits = {series: terms.credit for series, terms in allowed.terms.items()}
    elif where == meter.FILE:
        credits = {series: topic.get("credit") for topic in content.get("topics", {}).values()
                   for series in _with_daily(topic.get("series"))}
    found = []
    for series in sorted(held):
        if series.startswith("unknown:"):  # published.series_of: a figure whose id names no known series
            figure = series.removeprefix("unknown:")
            figure = figure if FIGURE_ID.fullmatch(figure) else name(figure)
            found.append(f"holds a figure, {figure}, of no registered series")
        elif series not in allowed.terms:
            found.append(f"holds {name(series)}, which has no entry in the registry")
        elif not allowed.may("show", series):
            found.append(f"holds {series}, which may not be shown now")
        elif not credits.get(series):
            found.append(f"holds {series}, with no credit" + (f" in {NOTICES}" if where.startswith(FORECASTS) else ""))
    return found


def _with_daily(series):
    """An outlook series and the daily or weekly series shown beside it, whose values it carries."""
    return {series, *(feed.api_series for feed in FEEDS if feed.series_id == series)} if series else set()


def _series_in(where, content, allowed):
    """The series whose values a file holds. The index and series.json name every series without holding values."""
    name = where.rsplit("/", 1)[-1]
    if not isinstance(content, dict) or where in (STATUS, f"{FORECASTS}/{POINTER}", f"{published.STORE}/{published.LIST}") \
            or where.startswith(f"{FORECASTS}/") and name in ("index.json", NOTICES, DATES):
        return set()
    if where.startswith(f"{published.STORE}/"):
        return {series for item in content.get("items", ()) if not item.get("withheld")
                for series in published.series_of(item, allowed)}
    if where == meter.FILE:
        return {series for topic in content.get("topics", {}).values() if topic.get("state") == "shown"
                for series in _with_daily(topic.get("series"))}
    held = set()
    for key, inner in _fields(content):
        if key in ("series_id", "series") and isinstance(inner, str):
            held.add(inner)
        elif key == "accuracy" and isinstance(inner, dict) and inner.get("scored") is not False \
                and isinstance(inner.get("outcome_series"), str):
            # `outcome_series` names what forecasts are compared with. Unscored, the block holds none of its values
            # (Bank Rate's before it is first collected); scored, it holds errors worked out from them.
            held.add(inner["outcome_series"])
        elif key == "commodities" and isinstance(inner, list):
            held |= {each for each in inner if isinstance(each, str)}
    if feed := OBSERVATION_FILES.get(name):
        held.add(feed.api_series)
    code = name.removesuffix(".json")
    if code in {s.code for s in SERIES}:
        held.add(code)
        if content.get("latest_observations"):
            held |= _with_daily(code) - {code}
    return held


def _fields(value):
    """Every (key, value) of every object in a file, however deep."""
    if isinstance(value, dict):
        for key, inner in value.items():
            yield key, inner
            yield from _fields(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _fields(inner)


def _trial_texts(root, private):
    """The sentences and claims of private drafts that no published briefing holds, and the names of the drafts that
    cannot be read. A corrected briefing's earlier versions stay public (published.write_public), so their texts were
    published too."""
    if private is None:
        return set(), []
    versions = [each for record in published.stored(root) for each in (record, *published.earlier_versions(root, record))]
    shown = set().union(*(_texts(record) for record in versions))
    drafted, unread = set(), []
    for path in sorted((Path(private) / "drafts").glob("*.json")):
        try:
            drafted |= _texts(json.loads(path.read_text()))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            unread.append(path.name)
    return drafted - shown, unread


def _texts(briefing):
    """A briefing's or a draft's own words: its items' sentences and what their claims state."""
    return {text for item in briefing["items"]
            for text in [*(s["text"] for s in item["sentences"]),
                         *(claim.get("statement") for claim in item.get("claims", {}).values())]
            if isinstance(text, str) and text}


def _strings(value):
    """Every text in a file as it reads, unescaped, however deep."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, inner in value.items():
            yield key
            yield from _strings(inner)
    elif isinstance(value, list):
        for inner in value:
            yield from _strings(inner)


def _private(where, content, approved, trials, registry, name):
    found = []
    if isinstance(content, dict) and (str(content.get("format", "")).startswith("briefing-draft")
                                      or {"picking", "checking", *published.PRIVATE} & set(content)):
        found.append("is a private trial briefing")
    elif trials and any(trial in text for text in _strings(content) for trial in trials):
        # Compared with the parsed texts: in the raw file a quotation mark, backslash or tab is escaped.
        found.append("holds a sentence or claim of a trial briefing that was never published")
    if where.endswith(f"/{EVENTS}") and isinstance(content, dict):
        found += [f"event {event.get('id') if event.get('id') in approved else name(str(event.get('id')))} is not as "
                  "Karim approved it" for event in content.get("events", ())
                  if not _as_approved(event, approved.get(event.get("id")))]
    named = sorted({key for target in _targets(content) for key in target if key not in HMT_ROWS})
    if named:
        found.append(f"holds a forecast row other than the average, highest and lowest ({', '.join(map(name, named))})")
    registered = {entry["id"] for entry in sources(registry)}
    kept_off = sorted(_sources(content) - public_publishers(registry))
    found += [f"holds a document of {source if source in registered else name(source)}, which is kept off the public "
              "index" for source in kept_off]
    return found


def _as_approved(event, approved):
    """Whether a published event is Karim's as he approved it, less what the publish step may leave out
    (permitted._events): the series not shown now and their reasons, and EIA's words while they may not be quoted."""
    if approved is None:
        return False
    same = all(event.get(f) == approved.get(f) for f in EVENT_FIELDS
               if f != "commodities" and not (f in ("quote", "title") and event.get(f) is None))
    commodities = event.get("commodities") or []
    reasons = event.get("reasons") or []
    return same and bool(commodities) and set(commodities) <= set(approved["commodities"]) and \
        all(reason in approved.get("reasons", []) for reason in reasons)


def _targets(content):
    """The forecast targets of the Economy pages' files, wherever a part holds them."""
    parts = content.get("parts", ()) if isinstance(content, dict) else ()
    return [target for part in parts if isinstance(part, dict) and isinstance(part.get("forecasts"), dict)
            for target in part["forecasts"].get("targets", ()) if isinstance(target, dict)]


def _sources(content):
    """The publishers named as a document's source anywhere in a file, and documents.json's publishers."""
    found = {inner for key, inner in _fields(content) if key == "source_id" and isinstance(inner, str)}
    publishers = content.get("publishers") if isinstance(content, dict) else None
    return found | {each["id"] for each in publishers or () if isinstance(each, dict) and isinstance(each.get("id"), str)}


def _keys(raw, content, secrets, name):
    found = ["holds what looks like a key"] if KEY_FORMS.search(raw) else []
    named = {key for key, inner in _fields(content) if KEY_FIELD.search(key) and isinstance(inner, str) and inner}
    found += [f"holds a field named {name(field)}" for field in sorted(named)]
    found += [f"holds the value of {key}" for key, value in sorted(secrets.items()) if value in raw]
    return found
