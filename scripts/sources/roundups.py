"""Which of an outlet's documents are roundups of others' reports, told by their address."""

import re
from urllib.parse import urlsplit

# Clean Energy Wire's digests are at /news/brief-5-august-25. An outlet with no rule here has reports of its own only.
ROUNDUP_PATHS = {"clew": re.compile(r"^/news/(in-)?brief-\d{1,2}-[a-z]+-\d{2,4}(-\d+)?/?$")}


def is_roundup(source, url):
    rule = ROUNDUP_PATHS.get(source)
    return bool(rule and rule.match(urlsplit(url or "").path))
