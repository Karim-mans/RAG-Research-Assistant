"""Read one outlet's feed (RSS or Atom) into headlines: title, link and time, and nothing else it holds.

A feed is untrusted. Its size and the time spent on it are limited, a redirect may not leave the outlet's host, an XML
document type is refused, and an entry is dropped unless its link is one the registry allows for the outlet.
"""

from dataclasses import dataclass
from datetime import datetime, UTC
from email.utils import parsedate_to_datetime
from html import unescape
import re
import threading
import unicodedata
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import build_opener, HTTPRedirectHandler, Request

from lxml import etree

USER_AGENT = "MacroEnergyResearchAssistant/0.1"
MAX_BYTES = 3_000_000  # Carbon Brief's feed, which carries its articles' text, was 534 KB on 2026-12-20
MAX_SECONDS = 60
MAX_TITLE, MAX_LINK = 300, 500  # a longer title is text, not a title
PER_OUTLET = 3


class FeedError(ValueError):
    """A feed that cannot be used, with what was wrong."""


@dataclass(frozen=True)
class Headline:
    title: str
    url: str
    at: str  # UTC, as 2026-12-18T12:10:52Z


class _SameHost(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        old, new = urlsplit(request.full_url), urlsplit(newurl)
        if (new.scheme, new.netloc) != (old.scheme, old.netloc):
            raise FeedError(f"it redirects to another site, {new.scheme}://{new.netloc}")
        return super().redirect_request(request, fp, code, msg, headers, newurl)


def read(url, *handlers):
    """The feed's bytes, asked for once: a refusal or a failure waits for the next night. Tests pass handlers that
    answer in the network's place.

    A socket's own time limit starts again with every byte, so the reading is left to a thread that is given up on."""
    outcome = []

    def ask():
        try:
            outcome.append(_ask(url, handlers))
        except Exception as error:
            outcome.append(error)

    reading = threading.Thread(target=ask, daemon=True)
    reading.start()
    reading.join(MAX_SECONDS)
    if not outcome:
        raise FeedError(f"it took longer than {MAX_SECONDS} seconds")
    if isinstance(outcome[0], Exception):
        raise outcome[0]
    return outcome[0]


def _ask(url, handlers):
    request = Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with build_opener(_SameHost, *handlers).open(request, timeout=30) as response:
            raw = response.read(MAX_BYTES + 1)
    except HTTPError as error:
        with error:
            raise FeedError(f"the site answered {error.code}") from None
    if len(raw) > MAX_BYTES:
        raise FeedError(f"it is larger than {MAX_BYTES:,} bytes")
    return raw


def headlines(raw, link, now):
    """The newest headlines whose link matches the pattern `link`, at most PER_OUTLET. `now` is a time with a zone."""
    entries = _entries(raw)
    found = {}
    for entry in entries:
        headline = _headline(entry, link, now)
        if headline and (headline.url not in found or found[headline.url].at < headline.at):
            found[headline.url] = headline
    if not found:
        raise FeedError(f"none of its {len(entries)} entries is a headline that can be shown")
    return sorted(found.values(), key=lambda h: h.at, reverse=True)[:PER_OUTLET]


def _entries(raw):
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False, huge_tree=False)
    try:
        root = etree.fromstring(raw, parser)
    except etree.XMLSyntaxError as error:
        raise FeedError(f"it is not well-formed XML: {error}") from None
    if root.getroottree().docinfo.internalDTD is not None:
        raise FeedError("it declares an XML document type")
    return root.xpath("/rss/channel/item | /*[local-name()='feed']/*[local-name()='entry']")


def _headline(entry, link, now):
    title = _line("".join(entry.xpath("*[local-name()='title'][1]//text()")))
    url = "".join(entry.xpath("link[1]/text() | *[local-name()='link'][@href][not(@rel) or @rel='alternate'][1]/@href")).strip()
    at = _time("".join(entry.xpath("(pubDate | *[local-name()='updated'])[1]/text()")).strip())
    if not title or len(title) > MAX_TITLE or len(url) > MAX_LINK or not re.fullmatch(link, url) or not at or at > now:
        return None
    return Headline(title, url, f"{at:%Y-%m-%dT%H:%M:%SZ}")


def _line(text):
    """A title as one line, without invisible characters, which can reverse or hide the words beside them."""
    text = "".join(" " if c.isspace() else c for c in unescape(text))
    return " ".join("".join(c for c in text if unicodedata.category(c)[0] != "C").split())


def _time(text):
    """A moment in UTC, or None for one that is missing, incomplete or without a zone."""
    for parse in (datetime.fromisoformat, parsedate_to_datetime):
        try:
            moment = parse(text)
            return moment.astimezone(UTC) if moment.tzinfo else None
        except (ValueError, TypeError, OverflowError, IndexError):
            continue
    return None
