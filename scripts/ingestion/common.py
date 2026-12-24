"""HTTP, source registry and document extraction shared across collectors."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from email.utils import parsedate_to_datetime
from functools import cache
from http.client import HTTPException, IncompleteRead
import json
from math import ceil
from pathlib import Path
import sqlite3
import time
from collections.abc import Callable
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.request import BaseHandler, Request, build_opener

from lxml import html
from lxml.etree import LxmlError

from scripts.ingestion.refusals import explain, without_key
from scripts.ingestion.storage import store_article, store_asset
from scripts.sources.registry import sources as registry_sources


NAME = "MacroEnergyResearchAssistant/0.1"
# EIA refuses the plain name with 403 and accepts it with a link to who is asking (seen 2026-12-22).
LINKED_NAME = f"{NAME} (+https://github.com/Karim-mans/RAG-Research-Assistant)"


class _Named(BaseHandler):
    """Gives each request this project's name, by the host it goes to, so also each step of a redirect."""

    def http_request(self, request):
        host = urlsplit(request.full_url).hostname or ""
        eia = host == "eia.gov" or host.endswith(".eia.gov")
        request.add_unredirected_header("User-Agent", LINKED_NAME if eia else NAME)
        return request

    https_request = http_request


@cache
def _opener():  # made at the first request and kept, as urllib keeps its own
    return build_opener(_Named)


def urlopen(url, timeout):
    return _opener().open(url, timeout=timeout)


ONE_WAIT = 2 * 60  # seconds: the longest wait a site may ask for that is waited out
ALL_WAITS = 10 * 60  # and all the waits of one source's collection together


class LeftAlone(RuntimeError):
    """A site or source not asked any more, because it asked for longer waits than the nightly run can take: the
    Research Assistant is stopped until the run ends."""


_closed = {}  # host: (when it may be asked again, by time.monotonic, and why not before)


class _Limit:
    """What one run may ask a publisher for: so many requests, tries again included, in so many seconds."""

    def __init__(self, requests, seconds):
        self.requests, self.seconds, self.count, self.started = requests, seconds, 0, time.monotonic()

    def passed(self, wait=0):
        """Why no request may be sent after waiting this long, or None if one may."""
        if self.count >= self.requests:
            return f"Stopped after {self.count} requests, the most one run may make"
        if time.monotonic() - self.started + wait > self.seconds:
            return f"Stopped after {self.seconds} seconds, the longest one run may take"
        return None


class _Waits:
    """The waits of one source's collection between tries, and its limit on requests if it has one (limited)."""

    def __init__(self):
        self.spent, self.over, self.limit = 0, None, None

    def check(self, url):
        until, reason = _closed.get(urlsplit(url).hostname, (0, None))
        if reason := self.over or (reason if time.monotonic() < until else None):
            raise LeftAlone(reason)

    def wait(self, url, seconds, error):
        """Wait before the next try, or raise LeftAlone if that is too long."""
        refused = isinstance(error, HTTPError)
        host = urlsplit((error.url if refused else None) or url).hostname  # after a redirect, where it led
        if seconds > ONE_WAIT:
            reason = (f"{host} asked us to wait {_minutes(seconds)}, more than the {_minutes(ONE_WAIT)} allowed, so it is "
                      "left alone until then")
            for asked in {host, urlsplit(url).hostname}:
                _closed[asked] = time.monotonic() + seconds, reason
        elif self.spent + seconds > ALL_WAITS:
            reason = self.over = (f"waiting for {host} came to more than the {_minutes(ALL_WAITS)} allowed for a source, "
                                  "so it is not asked again tonight")
        elif self.limit and (passed := self.limit.passed(seconds)):
            reason = self.over = passed
        else:
            if self.limit:
                self.limit.count += 1  # the try that follows
            self.spent += seconds
            if refused:
                error.close()  # its connection need not stay open meanwhile
            time.sleep(seconds)
            return
        if refused:
            explain(error, url)
            said = str(error)
        else:
            said = without_key(str(error), url)
        raise LeftAlone(f"{said}; {reason}")


def _minutes(seconds):
    return f"{ceil(seconds / 60)} minutes"


_waits = ContextVar("waits", default=None)


@contextmanager
def limited_waits():
    """Count every wait inside towards one limit, ALL_WAITS: a source's collection."""
    token = _waits.set(_Waits())
    try:
        yield
    finally:
        _waits.reset(token)


def _asked_wait(error):
    """The seconds a refusal's Retry-After asks for; None if it asks for none that can be read."""
    asked = ((error.headers or {}).get("Retry-After") or "").strip()
    try:
        if asked.isdecimal():
            return int(asked[:12])  # a number with more digits is as far beyond any limit
        return (parsedate_to_datetime(asked) - datetime.now(timezone.utc)).total_seconds()
    except (TypeError, ValueError, OverflowError):
        return None


def fetch(url):
    request = Request(url)
    waits = _waits.get() or _Waits()
    waits.check(url)
    for attempt in range(4):
        try:
            with urlopen(request, timeout=35) as response:
                return response.read()
        except HTTPError as error:
            asked = _asked_wait(error)
            failure, delay = error, 2 ** attempt if asked is None else asked
            if error.code not in {408, 429, 500, 502, 503, 504} or (attempt == 3 and delay <= ONE_WAIT):
                explain(error, url)
                raise
        except (OSError, IncompleteRead) as error:
            if attempt == 3:
                raise
            failure, delay = error, 2 ** attempt
        waits.wait(url, max(1, delay), failure)


def paced(read, seconds):
    """Space out the start of consecutive requests for publishers that ask for a low request rate."""
    if not seconds:
        return read
    last = None

    def wrapped(url):
        nonlocal last
        if last is not None:
            time.sleep(max(0.0, last + seconds - time.monotonic()))
        last = time.monotonic()
        return read(url)

    return wrapped


def limited(read, requests, seconds):
    """Stop a run that asks a publisher for more than it should ever need. Inside limited_waits, each time fetch tries
    again counts too, and a wait that would pass the time is not begun. Checked before each request, so the last one
    may end after the time is up."""
    limit = _Limit(requests, seconds)
    if waits := _waits.get():
        waits.limit = limit

    def wrapped(url):
        if passed := limit.passed():
            raise RuntimeError(passed)
        limit.count += 1
        return read(url)

    return wrapped


def source_entry(source):
    return next(record for record in registry_sources() if record["id"] == source)


def endpoints(source):
    entry = source_entry(source)
    return {item["role"]: item["url"] for item in entry["access"] if "url" in item}


def parse_html(raw):
    return html.fromstring(raw, parser=html.HTMLParser(encoding="utf-8"))


def clean_text(element):
    return " ".join(" ".join(element.itertext()).split())


def table_rows(table, text=clean_text):
    """Cell records for each row of an HTML table in document order. A row without cells stays as [].

    Collectors apply their own caption, nesting and empty-row rules on top. Those rules are part of every
    saved snapshot's content hash, so changing one makes unchanged pages look like publisher revisions.
    """
    return [[{"text": text(cell), "element": cell.tag, "rowspan": cell.get("rowspan", "1"),
              "colspan": cell.get("colspan", "1")} for cell in row.xpath("./th|./td")]
            for row in table.xpath("./thead/tr|./tbody/tr|./tfoot/tr|./tr")]


def table_titles(raw):
    """The rows and label of each outermost table the page labels with aria-labelledby: the text of the elements it
    names, in order ("Chart title · Series · Unit").

    Read from the saved page rather than the parsed snapshot, so adding a label changes no snapshot's content hash.
    """
    page = parse_html(raw)
    found = []
    for table in page.xpath("//table[not(ancestor::table)][@aria-labelledby]"):
        labels = [clean_text(node) for key in table.get("aria-labelledby").split()
                  for node in page.xpath("//*[@id=$key]", key=key)[:1]]
        if title := " · ".join(label for label in labels if label):
            found.append((table_rows(table), title))
    return found


def links(node, url):
    return [{"label": clean_text(a), "url": urljoin(url, a.get("href"))}
            for a in node.xpath(".//a[@href]")
            if urlsplit(urljoin(url, a.get("href"))).scheme in {"http", "https"}]


def document(source, url, title, day, kind):
    return {
        "source": source, "url": url, "title": title, "published_on": day.isoformat(),
        "paragraphs": [], "links": [], "tables": [], "visuals": [],
        "metadata": {
            "document_id": f"{source}:{urlsplit(url).path.rstrip('/').rsplit('/', 1)[-1]}",
            "document_type": kind, "publisher_document_type": kind.replace("_", " "),
            "language": "en", "published_at": None, "published_at_source": None,
            "authors": [], "publisher_tags": [], "byline": None,
            "updated_at": None, "raw_media_type": "text/html",
        },
    }


def extract_body(doc, roots):
    references = {}
    for root in roots:
        nodes = root.xpath(".//p[not(ancestor::li) and not(ancestor::table)] | "
                           ".//li[not(.//li) and not(ancestor::table)] | "
                           ".//h2 | .//h3 | .//h4 | .//blockquote[not(.//p)]")
        lines = [clean_text(node) for node in nodes]
        for line in (lines if any(lines) else [clean_text(root)]):
            if line and (not doc["paragraphs"] or doc["paragraphs"][-1] != line):
                doc["paragraphs"].append(line)
        for table in root.xpath(".//table[not(ancestor::table)]"):
            rows = table_rows(table)
            if any(rows):
                caption = " ".join(clean_text(c) for c in table.xpath("./caption"))
                doc["tables"].append({"ordinal": len(doc["tables"]) + 1, "caption": caption or None, "rows": rows})
        for ref in links(root, doc["url"]):
            references[ref["label"], ref["url"]] = ref
        for image in root.xpath(".//figure//img[@src] | .//img[@src and @alt]"):
            captions = image.xpath("ancestor::figure[1]//figcaption")
            if image.get("alt") or captions:
                doc["visuals"].append({"asset_url": urljoin(doc["url"], image.get("src")),
                                       "description": image.get("alt"),
                                       "caption_and_credit": " ".join(clean_text(c) for c in captions)})
    doc["links"] = list(references.values())


def word_count(doc):
    cells = (cell["text"] for table in doc["tables"] for row in table["rows"] for cell in row)
    return sum(len(text.split()) for text in (*doc["paragraphs"], *cells))


@dataclass
class Collection:
    db: sqlite3.Connection
    data_dir: Path
    since: date
    until: date
    read: Callable[[str], bytes] = fetch
    processed: int = 0
    added: int = 0
    files: int = 0
    observations: int = 0  # new or revised values from a data API, which are not documents
    # The coverage start on an automatic resume, the oldest release to check for late attachments; None when the
    # window was asked for with --since, which stays bounded.
    reconcile_since: date | None = None
    # The days a server run left out because they were too far back for one night ("DAY to DAY"), or None.
    not_collected: str | None = None
    # The last day the collector can vouch for, when that is before the window's end: a resume starts from it.
    complete_through: date | None = None
    notes: list[str] = field(default_factory=list)  # what someone should look at, though nothing failed (note)
    unreachable: bool = False  # a held page could not be reached, so no other is asked for again in this run

    def includes(self, day, since=None):
        """Whether the day is in the window, or in one that starts at `since` instead."""
        return (since or self.since) <= day <= self.until

    def since_again(self, back):
        """Where a resumed run starts when it also looks again at what came out up to `back` before it, which the
        publisher may have corrected or listed late. A window asked for by hand stays as it is, and so does one that
        starts after days left out, which nobody has read once."""
        if not self.reconcile_since or self.not_collected:
            return self.since
        return max(self.since - back, self.reconcile_since)

    def note(self, text):
        """Tell whoever runs this something that does not fail the source. A nightly run emails it."""
        print(text, flush=True)
        if text not in self.notes:
            self.notes.append(text)

    def held(self, url):
        """The newest copy the archive holds of a page, or None."""
        row = self.db.execute("SELECT document_json FROM snapshots WHERE url = ? ORDER BY id DESC LIMIT 1", (url,)).fetchone()
        return json.loads(row[0]) if row else None

    def renew(self, url, held, collect):
        """Call `collect`, which reads this address and saves what it finds. Gives its result.

        What the archive does not hold must be read, or the source fails and asks for it again on its next run. What it
        holds (`held`) is only looked at again for a correction: if it cannot be read, the copy held stays, a note says
        so, and the source goes on. Once a held page could not be reached, no other is asked for again in this run."""
        if held and self.unreachable:
            return None
        try:
            return collect()
        except (OSError, HTTPException, RuntimeError, ValueError, LookupError, LxmlError) as error:
            if not held:
                raise
            missing = isinstance(error, HTTPError) and error.code in (404, 410)
            self.unreachable = isinstance(error, (OSError, HTTPException, RuntimeError)) and not missing
            self.note(f"{url} could not be read again ({type(error).__name__}: {' '.join(str(error).split())[:200]}). "
                      "The copy held stays.")
            return None

    def page(self, url, parse, *, since=None, unrevised=()):
        """Read a page and save the document `parse` makes of its bytes, or nothing if it gives None. A page held is
        renewed (renew), and one with less than half its words counts as unreadable: most likely it is an error page."""
        held = self.held(url)

        def collect():
            raw = self.read(url)
            doc = parse(raw)
            if doc is None:
                return
            if held and 2 * word_count(doc) < word_count(held):
                raise ValueError("it has less than half the words it had")
            self.save(doc, raw, unrevised=unrevised, since=since)

        self.renew(url, held, collect)

    def save(self, doc, raw, unrevised=(), since=None):
        """Store the page; `unrevised` names fields whose change alone is not a publisher revision (store_article).
        `since` reaches back before the window, for a publisher that changes a document and keeps its first date."""
        if not self.includes(date.fromisoformat(doc["published_on"]), since):
            raise ValueError(f"Release outside collection window: {doc['url']}")
        if not (doc["paragraphs"] or doc["tables"] or doc["visuals"]):
            raise ValueError(f"No source content at {doc['url']}")
        self.added += store_article(self.db, doc, raw, unrevised=unrevised)
        self.processed += 1

    def asset(self, source, kind, url, raw, directory, filename, **metadata):
        """Save a file, unless it is one that could not be read (evidence.Unreadable). Saved, it would stand in the way
        of the right one: a source goes back only over files it does not have."""
        if kind != "archive":
            from .evidence import check_readable  # which needs this module

            check_readable(raw, url)
        result = store_asset(self.db, self.data_dir, source, kind, url, raw, directory, filename, metadata)
        self.files += 1
        return result
