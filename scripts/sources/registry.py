"""Read the source registry (sources.json at the repository root): each publisher's licence, credit line and
whether its text may be shown publicly.

Three fields per entry form the licence gate:
- `licence`: the licence name, such as "Open Government Licence v3.0";
- `credit`: the credit line to display beside the publisher's material;
- `public_index`: true if public display is allowed, false if not.

A source may run on the server only with all three recorded and public display allowed, and the public index and
its bundle hold only those sources. The Sources page reads the same fields.

`official` says whether the publisher is a public body (a government department, regulator, central bank, statistics
office or parliament) and not an outlet or a research group. The news list holds official publishers only.

`briefing` says "journalism" for an outlet the daily briefing may also draw on. It makes nothing official: only the
briefing reads it, and it names the outlet for what it is (scripts/briefing/outlets.py).

`searched: false` marks a source whose saved files are figures for the pages only (BEA's PCE table, EIA's daily
prices, the Treasury's averages): its snapshots are never exported as passages, so they are never embedded, never in
either index and never seen by the Assistant. It is separate from `public_index`, which also decides whether a source
may run on the server at all.
"""

import json
from pathlib import Path
import re
from urllib.parse import urlsplit

from scripts.sources.publishers import PUBLISHERS

REGISTRY = Path(__file__).resolve().parents[2] / "sources.json"


class LicenceError(ValueError):
    """A source cannot run on the server: its licence fields are missing, or public display is not allowed."""


def sources(registry=REGISTRY):
    return json.loads(Path(registry).read_text())["sources"]


def missing_licence_fields(entry):
    """The licence fields an entry lacks: a blank licence or credit counts as missing, as does a non-boolean flag."""
    missing = [field for field in ("licence", "credit") if not str(entry.get(field) or "").strip()]
    return missing + ([] if isinstance(entry.get("public_index"), bool) else ["public_index"])


def public_publishers(registry=REGISTRY):
    """Publishers whose registry entry records a licence and credit line and says "public_index": true.

    Anything else is left out of the public index: a publisher marked false (such as the Bank of England, whose text
    needs permission to reuse), one with no mark or licence fields, and one missing from the registry, so a new
    publisher is private until someone records its licence.
    """
    return frozenset(entry["id"] for entry in sources(registry)
                     if entry.get("public_index") is True and not missing_licence_fields(entry))


def official_publishers(registry=REGISTRY):
    """Publishers whose registry entry says "official": true. One that does not say is not taken for official."""
    return frozenset(entry["id"] for entry in sources(registry) if entry.get("official") is True)


def unsearched_publishers(registry=REGISTRY):
    """Publishers whose registry entry says "searched": false. One that does not say is searched."""
    return frozenset(entry["id"] for entry in sources(registry) if entry.get("searched") is False)


def briefing_outlets(registry=REGISTRY):
    """The outlets a briefing may draw on: marked "briefing": "journalism", not official, and in the public index."""
    return frozenset(entry["id"] for entry in sources(registry) if entry.get("briefing") == "journalism"
                     and entry.get("official") is not True) & public_publishers(registry)


def briefing_publishers(registry=REGISTRY):
    """Everyone a briefing may draw on: the public index's official publishers, and those outlets."""
    return (official_publishers(registry) & public_publishers(registry)) | briefing_outlets(registry)


EIA_NAME = re.compile(r"\bEIA\b|Energy Information Administration")


def is_eia(entry):
    """Whether a registry source is EIA's, or cannot be placed. This is the one rule the news lists, the Assistant, the
    MCP server and the off switch go by.

    A source counts as EIA's by its ID, its publisher's name (in the registry or in scripts/sources/publishers.py) or
    any address it records at eia.gov, so one added later needs no list edited. A source that records no address, or
    one that cannot be read, cannot be placed and counts as EIA's too, so whoever leaves out EIA's items leaves it out.
    """
    source_id = entry["id"]
    addresses = [entry.get("terms_url"), *(access.get("url") for access in entry.get("access", ()))]
    hosts = {urlsplit(address).hostname or "" for address in addresses if address}
    return (source_id.startswith("eia") or bool(EIA_NAME.search(entry.get("publisher") or ""))
            or bool(EIA_NAME.search(PUBLISHERS.get(source_id, ""))) or not hosts or not all(hosts)
            or any(host == "eia.gov" or host.endswith(".eia.gov") for host in hosts))


def publishers_besides_eia(registry=REGISTRY):
    """The sources that are known not to be EIA's (is_eia). Whoever leaves out EIA's items keeps only these."""
    return frozenset(entry["id"] for entry in sources(registry) if not is_eia(entry))


def eia_publishers(registry=REGISTRY):
    """The searchable publishers whose text is withheld with EIA's: EIA's own and any the registry cannot place."""
    return frozenset(PUBLISHERS) - publishers_besides_eia(registry)


def check_server_source(source, registry=REGISTRY):
    """Raise LicenceError unless the source may be collected on the server."""
    entry = next((entry for entry in sources(registry) if entry["id"] == source), None)
    if entry is None:
        raise LicenceError(f"{source} cannot run on the server: it has no entry in the source registry ({registry}).")
    missing = missing_licence_fields(entry)
    if missing:
        raise LicenceError(f"{source} cannot run on the server: its registry entry has no {', '.join(missing)}. "
                           "Record its licence, the credit line to display and whether public display is allowed "
                           f"(public_index) in {registry} first.")
    if entry["public_index"] is not True:
        raise LicenceError(f"{source} cannot run on the server: its registry entry marks public display as not allowed "
                           "(\"public_index\": false). Collect it locally instead.")
