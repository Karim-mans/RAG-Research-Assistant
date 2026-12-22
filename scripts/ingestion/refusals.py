"""What a publisher said when it refused a request, kept for the run's record: the content type and the start of the
page, which tell a refusal by the network in front of a site ("Access Denied") from one by the service itself.

Such pages often repeat the address they refuse, which is left out. An address can also carry a key (EIA's data API takes
it nowhere else), and a page could write that in more ways than can be listed. So of an answer to a request with a key,
only ordinary words are kept, and nothing at all if they still spell out a part of the key.
"""

from contextlib import suppress
from html import unescape
import re
import time
from urllib.parse import parse_qsl, unquote, urlsplit

from lxml import etree, html

PAGE_BYTES = 65_536  # read of a refusal
READING = 10  # seconds after which no more of it is waited for
SHOWN = 300  # characters kept of its text
KEY_PART = 8  # the shortest run of a key's letters that counts as showing it
KEY_NAME = re.compile(r"(.*[_-])?(key|token|secret)|apikey", re.I)
SEPARATORS = re.compile(r"""([\s"<>]+)""")
# Lower case, capitalised or all capitals, joined by underscores at most: "Forbidden", "don't", "API_KEY_INVALID". No
# single letters but these, since a key could be spelled out in them.
ORDINARY = re.compile(r"[aAI]|[A-Za-z][a-z']+(_[a-z]+)*|[A-Z]{2,}(_[A-Z]+)*")
TYPES = {"text/html", "text/plain", "text/xml", "application/json", "application/xml", "application/problem+json"}


def explain(error, url):
    """Add to an HTTPError's message what came with it. Its status and type stay, so callers handle it as before."""
    try:
        kind = ((error.headers or {}).get("Content-Type") or "no content type").partition(";")[0].strip().lower()
        text = _shown(_text(_page(error), kind), url)
        kind = kind if kind in TYPES else _shown(kind, url) or "another type"
        error.msg = f"{_shown(str(error.msg), url)} ({kind}{': ' if text else ''}{text})"
    except Exception:  # never in place of the refusal itself
        error.msg = "refused, with an answer that could not be read"


def without_key(message, url):
    """An error's message about a request, safe to keep though the address carries a key."""
    try:
        return _shown(message, url)
    except Exception:
        return "its message could not be read"


def _page(error):
    page, until = b"", time.monotonic() + READING
    with suppress(Exception):  # what arrived before it broke off is still worth reporting
        while len(page) < PAGE_BYTES and time.monotonic() < until and (part := error.read1(PAGE_BYTES - len(page))):
            page += part
    return page


def _text(page, kind):
    text = page.decode("utf-8", "replace")
    if "html" in kind and text.strip():
        try:
            tree = html.fromstring(text.encode(), parser=html.HTMLParser(encoding="utf-8"))
        except etree.ParserError:  # nothing but comments, say
            return ""
        text = " ".join(tree.xpath("//text()[not(ancestor::script or ancestor::style)]"))
    return text


def _shown(text, url):
    """The start of a text on one line, with nothing of the address asked for."""
    for _ in range(3):  # an address inside an address is encoded again
        text = unquote(unescape(text))
    text = "".join(c if c.isprintable() else " " for c in text.replace("\\/", "/"))
    keys = [_letters(value) for name, value in parse_qsl(urlsplit(url).query) if KEY_NAME.fullmatch(name)]
    if keys:
        words = (word.strip(".,:;!?()[]{}") for word in SEPARATORS.split(text))
        text = " ".join(word for word in words if ORDINARY.fullmatch(word))
    else:
        text = "".join("[address]" if _is_address(word) else word for word in SEPARATORS.split(text))
    text = " ".join(text.split())
    text = text if len(text) <= SHOWN else f"{text[:SHOWN]}..."
    if any(key[start:start + KEY_PART] in _letters(text)
           for key in keys if key for start in range(max(1, len(key) - KEY_PART + 1))):
        return "left out, since it repeats the request's key"
    return text


def _letters(text):
    return "".join(filter(str.isalnum, text)).lower()


def _is_address(word):
    return "://" in word or "=" in word.partition("?")[2]
