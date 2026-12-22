"""What a publisher said when it refused a request, kept for the run's record: the content type and the start of the
page, which tell a refusal by the network in front of a site ("Access Denied") from one by the service itself.

An address can carry a key (EIA's data API takes it nowhere else) and such pages often repeat the address they refuse,
so no address and no part of a key is kept, however the page writes them. Where a part of one would still show, the page
is left out.
"""

from html import unescape
import re
from urllib.parse import parse_qsl, unquote, urlsplit

from lxml import html

PAGE_BYTES = 65_536  # read of a refusal
SHOWN = 300  # characters kept of its text
KEY_PART = 8  # the shortest run of a key's letters and digits that counts as showing it
WORD = re.compile(r"""[^\s"'<>]+""")


def explain(error, url):
    """Add to an HTTPError's message what came with it. Its status and type stay, so callers handle it as before."""
    try:
        page = error.read(PAGE_BYTES)
    except Exception:  # the status is still worth reporting
        page = b""
    kind = re.match(r"[\w.+-]+/[\w.+-]+", (error.headers or {}).get("Content-Type") or "")
    kind = kind.group()[:60] if kind else "no content type"
    try:
        text = _text(page, kind)
    except Exception:
        text = "a page that cannot be read"
    keys = _keys(url)
    kind, text = _without(kind, keys), _without(text, keys)
    error.msg = f"{_without(str(error.msg), keys)} ({kind}{': ' if text else ''}{text})"


def _text(page, kind):
    cut = len(page) == PAGE_BYTES
    text = page.decode("utf-8", "replace")
    if "html" in kind and text.strip():
        tree = html.fromstring(text.encode(), parser=html.HTMLParser(encoding="utf-8"))
        text = " ".join(tree.xpath("//text()[not(ancestor::script or ancestor::style)]"))
    if cut:  # its last word may be the start of an address
        text = text.rstrip().rpartition(" ")[0]
    return text


def _keys(url):
    """The letters and digits of each key in the address's query."""
    return [_squashed(value) for name, value in parse_qsl(urlsplit(url).query) if re.search("key|token|secret", name, re.I)]


def _squashed(text):
    return "".join(filter(str.isalnum, text)).lower()


def _is_address(word):
    return "://" in word or "=" in word.partition("?")[2]


def _without(text, keys):
    """The start of a text on one line, with its addresses replaced; a note instead if a part of a key would show."""
    for _ in range(3):  # an address inside an address is encoded again
        text = unquote(unescape(text))
    text = WORD.sub(lambda word: "[address]" if _is_address(word.group()) else word.group(), text.replace("\\/", "/"))
    text = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    text = text if len(text) <= SHOWN else f"{text[:SHOWN]}..."
    shown = _squashed(text)
    for key in keys:
        if any(key[start:start + KEY_PART] in shown for start in range(max(1, len(key) - KEY_PART + 1))):
            return "left out, since it repeats the request's key"
    return text
