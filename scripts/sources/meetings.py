"""Identify the policy meeting a Bank of England or Federal Reserve document belongs to.

The month is the meeting's, not the publication's: the minutes of a Fed meeting come out about three weeks
later, sometimes in the next month, and the Bank of England's summary and minutes name their meeting month.
The title and the URL each carry it, and the collector records a Fed meeting's last day (`meeting_ended_on`); a
document where these disagree is left untagged.
"""

import re
from urllib.parse import urlsplit

from .cpi import MONTH_PATTERN, MONTHS, month_key

MEETING_FAMILY = "monetary_policy_meeting"

# Fed statements, minutes and projection tables carry the meeting date in the title and in the file name.
FED_TITLE = re.compile(r"(?:Minutes of the Federal Open Market Committee|FOMC (?:policy statement|economic projections))"
                       r" [-–—] (\d{4})-(\d{2})-\d{2}")
FED_URL = re.compile(r"/(?:monetarypolicy/fomc(?:minutes|projtabl)|newsevents/pressreleases/monetary)(\d{4})(\d{2})\d{2}[a-z]?\.htm")
# "Bank Rate maintained at 4% - September 2025", with or without "Monetary Policy Summary and Minutes" after it.
BOE_TITLE = re.compile(rf"Bank [Rr]ate .* - ({MONTH_PATTERN}) (\d{{4}})(?: Monetary Policy Summary and Minutes)?", re.I)
BOE_URL = re.compile(rf"/monetary-policy-summary-and-minutes/\d{{4}}/({MONTH_PATTERN})-(\d{{4}})/?$", re.I)


def meeting_metadata(doc):
    """The release tags of a document of a meeting, or none when it is not one or its title and URL disagree."""
    title, path = doc["title"], urlsplit(doc["url"]).path
    if doc["source"] == "fed":
        matches = [FED_TITLE.fullmatch(title), FED_URL.fullmatch(path)]
        periods = {f"{m[1]}-{m[2]}" for m in matches if m}
        if ended := doc.get("meeting_ended_on"):
            periods.add(ended[:7])
    elif doc["source"] == "boe":
        periods = {month_key(m) for m in (BOE_TITLE.fullmatch(title), BOE_URL.fullmatch(path)) if m}
    else:
        return {}
    return {"release_family": MEETING_FAMILY, "reference_period": periods.pop()} if len(periods) == 1 else {}
