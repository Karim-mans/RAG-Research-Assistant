"""The Sources page's list: every publisher whose documents, figures or headlines the site shows, with its licence,
credit line and terms, whether the Research Assistant can search it, and what of it is not shown at the moment.
"""

from datetime import datetime, UTC
from pathlib import Path

from scripts.deploy.permitted import ECONOMY, FORECASTERS, figures_held
from scripts.forecasts.file_format import OBSERVATION_FILES
from scripts.headlines import strip
from scripts.news_attention import meter
from scripts.retrieval.index import SearchIndex, searchable_publishers, serves
from scripts.retrieval.keyword import open_catalog
from scripts.sources.permissions import permissions
from scripts.sources.publishers import PUBLISHERS
from scripts.sources.registry import REGISTRY, sources

GDELT = "gdelt"  # its figures are the news meter's, which is no data series


def source_list(index: SearchIndex, registry=REGISTRY, *, collected: dict[str, str] | None = None) -> list[dict]:
    """The MCP server's list: registry entries for the publishers in the archive (PUBLISHERS) that this index may show,
    in registry order.

    The registry also records sources that are never collected, which the site cannot serve, and the public index
    leaves out publishers marked "public_index": false. `collected` is each publisher's collection date from the last
    successful daily run (api/events.py); a publisher it lacks has none yet. The two dates differ on purpose: a quiet
    publisher's latest release stays old while collection, the date the site last checked it, moves on.
    """
    latest = latest_releases(index)
    collected = collected or {}
    return [{**{field: entry.get(field) for field in ("id", "publisher", "licence", "credit", "terms_url")},
             "latest_release": latest.get(entry["id"]), "collected_through": collected.get(entry["id"])}
            for entry in sources(registry)
            if entry["id"] in PUBLISHERS and serves(index.publishers, entry["id"])]


def held_figures(directory: Path | None) -> frozenset[str]:
    """The data series the served bundle's files hold values of, those switched off included. Read once per loaded
    bundle, as its forecast dates are (api/forecasts.py)."""
    if directory is None or not directory.is_dir() or directory.is_symlink():
        return frozenset()
    paths = [directory / name for name in ("index.json", *ECONOMY, FORECASTERS, *OBSERVATION_FILES)]
    return figures_held({path.name: path.read_bytes() for path in paths if path.is_file() and not path.is_symlink()})


def site_sources(index: SearchIndex, figures: frozenset[str], root: Path | None, public: Path | None,
                 registry=REGISTRY, *, collected: dict[str, str] | None = None) -> list[dict]:
    """Every registry entry with something on the site, in registry order. A publisher that has nothing yet is left out.

    `figures` are the series held (held_figures). `root` is the folder of the bundles, where what is switched off, the
    headlines and the news history are kept, and `public` the one the pages read headlines and the news meter from.
    Without it (local use) they show neither. Each entry says:

    - `search`: "yes" if the Research Assistant can search its documents, "paused" while they are withheld, else "no";
    - `shown`: "figures" and "headlines", where the pages show some;
    - `figures`: the data series of it that the pages show, by name;
    - `not_shown`: what the site has of it but does not show at the moment, by name.
    """
    allowed = permissions(root, registry)
    searchable, withheld = searchable_publishers(index.keywords, index.publishers), allowed.withheld_publishers()
    beside = {"headlines": ("Headlines", strip.held(root, registry=registry), strip.shown(public, datetime.now(UTC))),
              "figures": ("News meter", {GDELT} if meter.held(root) else (), {GDELT} if meter.shown(public) else ()),
              } if root and public else {}
    outlets, latest, collected = strip.outlets(registry), latest_releases(index), collected or {}
    listed = []
    for entry in sources(registry):
        id_, shown, figures_shown, hidden = entry["id"], [], [], []
        for terms in (terms for terms in allowed.terms.values() if terms.source == id_ and terms.id in figures):
            if allowed.on_pages(terms.id):
                shown = ["figures"]
                figures_shown.append(terms.label)
            else:
                hidden.append(terms.label)
        for kind, (name, held, on_pages) in beside.items():
            if id_ in on_pages:
                shown.append(kind)
            elif id_ in held:
                hidden.append(name)
        if not (id_ in searchable or shown or hidden):
            continue
        listed.append({**{field: entry.get(field) for field in ("id", "publisher", "licence", "credit", "terms_url")},
                       "credit": entry.get("credit") or (outlets[id_].credit if id_ in outlets else None),
                       "search": "no" if id_ not in searchable else "paused" if id_ in withheld else "yes",
                       "shown": shown, "figures": figures_shown, "not_shown": hidden,
                       "latest_release": latest.get(id_), "collected_through": collected.get(id_)})
    return listed


def latest_releases(index: SearchIndex) -> dict[str, str]:
    """Each publisher's latest release date in the keyword index being searched, read on every request.

    That index is the one visitors search, so the dates match what they can find; the daily run records the same
    date as `latest_release` in its coverage. The public index is served only from a bundle (api/config.py), which
    changes only at a run's switch step, so a failed run leaves the dates as they were. Empty until an index is built.
    """
    if not index.keywords.is_file():
        return {}
    with open_catalog(index.keywords) as (_, db):
        return dict(db.execute("SELECT source_id, max(published_on) FROM releases GROUP BY source_id"))
