"""Identify the reporting period from publisher evidence in CPI snapshots."""

import re
from urllib.parse import urlsplit


MONTHS = "January February March April May June July August September October November December".split()
MONTH_PATTERN = "|".join(MONTHS)
BLS_HEADING = re.compile(rf"^\s*Consumer Price Index\s*[-–—:]\s*({MONTH_PATTERN})\s+(\d{{4}})\s*$", re.I | re.M)
ONS_HEADING = re.compile(rf"^Consumer price inflation, UK:\s*({MONTH_PATTERN})\s+(\d{{4}})\s*$", re.I)
ONS_EDITION = re.compile(rf"/bulletins/consumerpriceinflation/({MONTH_PATTERN})(\d{{4}})(?:/previous/v\d+)?/?$", re.I)
CPI_FAMILY = "consumer_price_index"
# Months BLS gave no US consumer price index for, with the reason a page can give. They are never filled in.
US_CPI_NEVER_PUBLISHED = {
    "2025-10": "the Bureau of Labor Statistics published no figure for October 2025, because of that year's lapse in "
               "government funding",
}


def month_key(match):
    return f"{match[2]}-{MONTHS.index(match[1].title()) + 1:02}"


def is_superseded(source, url):
    """Whether this is an earlier version of a corrected ONS bulletin, which the ONS keeps under /previous/vN."""
    return source == "ons" and "/previous/v" in urlsplit(url).path


def superseded_metadata(doc):
    """The release tags of a version that a corrected ONS bulletin replaced: the bulletin's own, or none for any other
    document. A search shows it only for a day before the correction (scripts.retrieval.corpus)."""
    if not is_superseded(doc["source"], doc["url"]):
        return {}
    return monthly_metadata({**doc, "url": doc["url"].partition("/previous/v")[0]})


def monthly_metadata(doc):
    """Leave the fields unknown when publisher identifiers disagree or are absent."""
    meta, title = doc["metadata"], doc["title"]
    kind = meta.get("document_type")
    if doc["source"] == "ons" and kind == "statistical_bulletin":
        path = urlsplit(meta.get("release_url") or doc["url"]).path
        matches = [ONS_EDITION.search(path), ONS_HEADING.fullmatch(title)]
    elif doc["source"] == "bls":
        url = urlsplit(meta.get("publisher_url") or doc["url"])
        is_cpi_pdf = (url.hostname in {"bls.gov", "www.bls.gov"} and
                      re.fullmatch(r"/news\.release/archives/cpi_\d{8}\.(?:htm|pdf)", url.path))
        if kind != "cpi_release" and not (kind == "source_file" and is_cpi_pdf):
            return {}
        pages = meta.get("pdf_pages") or []
        matches = [BLS_HEADING.fullmatch(title), BLS_HEADING.search(pages[0]) if pages else None]
    else:
        return {}
    periods = {month_key(match) for match in matches if match}
    if doc["source"] == "ons" and "/previous/" in path + urlsplit(doc["url"]).path:
        # ONS keeps a corrected bulletin's earlier versions under /previous/vN; the current one is the edition.
        return {"release_family": CPI_FAMILY}
    if len(periods) == 1:
        return {"release_family": CPI_FAMILY, "reference_period": periods.pop()}
    # Keep conflicting editions out of the untagged-title fallback.
    return {"release_family": CPI_FAMILY} if periods or doc["source"] == "bls" else {}
