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
"""

import json
from pathlib import Path
from urllib.parse import urlsplit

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


def publishers_besides_eia(registry=REGISTRY):
    """The sources that are known not to be EIA's: they record addresses, all can be read, and none is at eia.gov.

    EIA is told by its address and not by a name or an ID, because a collector reads where to collect from its entry: a
    source of EIA's added later cannot work without one. Whoever leaves out EIA's items keeps only these, so a source
    nobody can place is left out too.
    """
    others = set()
    for entry in sources(registry):
        addresses = [entry.get("terms_url"), *(access.get("url") for access in entry.get("access", ()))]
        hosts = {urlsplit(address).hostname or "" for address in addresses if address}
        if hosts and all(hosts) and not any(host == "eia.gov" or host.endswith(".eia.gov") for host in hosts):
            others.add(entry["id"])
    return frozenset(others)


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
