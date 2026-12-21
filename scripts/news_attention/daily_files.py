"""GDELT's daily knowledge graph files, version 1: one zipped file a day of English news, each row grouping articles
by the people, places and themes in them, with every article's address.

A file is downloaded to a temporary file, read as a stream (never unzipped into memory) and deleted by the caller.
Only counts come out of it, never an address or a title. Only two kinds of address are ever requested: a day's
file and GDELT's list of files with their sizes.

Free to use with a credit and a link to https://www.gdeltproject.org/.
"""

from datetime import datetime
import re
import struct
from urllib.parse import unquote, urlsplit
from urllib.request import Request, urlopen
import zlib

FOLDER = "https://data.gdeltproject.org/gkg/"
LISTING = FOLDER + "filesizes"
DAY_FILE = re.compile(r"(\d{8})\.gkg\.csv\.zip")
USER_AGENT = "news-attention-counter/1"  # generic, with no personal details

# The method: which stories count for each topic. Saved with every value; changing it starts a new history.
OIL_TAGS = ("ECON_OILPRICE",)
GAS_TAGS = ("ENV_NATURALGAS",)
# Gas needs one of these as well: with them about 60% of stories were relevant in a small hand sample, against 23%
# with the natural gas tag alone (docs/news-attention.md, checks of 21 December 2026).
GAS_MARKET_TAGS = ("WB_539_OIL_AND_GAS_POLICY_STRATEGY_AND_INSTITUTIONS", "WB_548_PPP_IN_OIL_AND_GAS",
                   "WB_549_OIL_AND_GAS_SYSTEMS", "WB_1751_LIQUEFIED_NATURAL_GAS", "WB_1768_OIL_AND_GAS_PIPELINE",
                   "WB_544_MID_AND_DOWNSTREAM_OIL_AND_GAS", "WB_2273_UPSTREAM_OIL_AND_GAS",
                   "WB_551_GAS_TRANSPORTATION_STORAGE_AND_DISTRIBUTION", "ECON_NATGASPRICE", "FUELPRICES")
METHOD = {
    "version": "stories-v1",
    "oil": {"all_of": list(OIL_TAGS)},
    "gas": {"all_of": list(GAS_TAGS), "one_of": list(GAS_MARKET_TAGS)},
    "story": ("Articles that GDELT put in one row, rows that share an article, and articles whose addresses carry the "
              "same headline words (at least five alphabetic words) count as one story, which is about a topic if any "
              "of its rows carries the topic's tags. Stories are grouped within one day's file."),
}
MIN_SLUG_WORDS = 5


class Unreadable(ValueError):
    """The file could not be read to its end."""


def day_address(day):
    return f"{FOLDER}{day:%Y%m%d}.gkg.csv.zip"


def allowed(url):
    """Only GDELT's list of files and its daily knowledge graph files are ever requested."""
    return url == LISTING or (url.startswith(FOLDER) and DAY_FILE.fullmatch(url[len(FOLDER):]) is not None)


def request(url, timeout):
    """Open an allowed address; any other is refused before anything is sent, and so is a redirect elsewhere."""
    if not allowed(url):
        raise ValueError(f"Not an address of GDELT's daily files: {url}")
    response = urlopen(Request(url, headers={"User-Agent": USER_AGENT}), timeout=timeout)
    if not allowed(response.geturl()):
        response.close()
        raise ValueError(f"GDELT redirected {url} to an address that is not allowed")
    return response


def download(url, path, *, timeout=120):
    """Save one allowed address to path, block by block. Raises if the answer is shorter than it said it would be."""
    with request(url, timeout) as response, open(path, "wb") as out:
        expected, received = response.headers.get("Content-Length"), 0
        while block := response.read(1 << 20):
            out.write(block)
            received += len(block)
    if expected is not None and received != int(expected):
        raise Unreadable(f"the download ended after {received:,} of {int(expected):,} bytes")
    return received


def listing(text):
    """{day: bytes} for every daily knowledge graph file in GDELT's list of files (lines of "BYTES NAME")."""
    files = {}
    for line in text.splitlines():
        size, _, name = line.strip().partition(" ")
        if found := DAY_FILE.fullmatch(name):
            files[datetime.strptime(found[1], "%Y%m%d").date()] = int(size)
    return files


def listing_text(*, timeout=60):
    """GDELT's list of files, as text (about 330 kB)."""
    with request(LISTING, timeout) as response:
        return response.read().decode("ascii", "replace")


def lines(file):
    """The lines of the one file in a zip, inflated block by block as the zip is read, so memory stays small.
    Raises Unreadable unless the compressed data ends where it should and its checksum matches."""
    head = file.read(30)
    if len(head) < 30 or head[:4] != b"PK\x03\x04":
        raise Unreadable(f"not a zip file: it starts with {head[:4]!r}")
    flags, method = struct.unpack("<HH", head[6:10])
    crc, = struct.unpack("<I", head[14:18])
    name_length, extra_length = struct.unpack("<HH", head[26:30])
    if method != 8:
        raise Unreadable(f"compression method {method}, not deflate")
    file.read(name_length + extra_length)
    inflate, rest, checksum = zlib.decompressobj(-15), b"", 0
    while not inflate.eof and (block := file.read(1 << 16)):
        data = inflate.decompress(block)
        checksum = zlib.crc32(data, checksum)
        parts = (rest + data).split(b"\n")
        rest = parts.pop()
        yield from parts
    if not inflate.eof:
        raise Unreadable("the file ended before its compressed data did")
    if not flags & 0x08 and checksum != crc:  # bit 3: the checksum follows the data instead
        raise Unreadable(f"its checksum is {checksum:08x}, not the {crc:08x} the zip gives")
    if rest:
        yield rest


def slug(url):
    """The headline words in an address, from its last part with at least five words, or "" if none has."""
    for part in reversed([p for p in unquote(urlsplit(url).path).lower().split("/") if p]):
        part = re.sub(r"\.(html?|php|aspx?|ece|cms)$", "", part)
        # Leave out numbers of four digits or more and hexadecimal IDs: they differ between copies of a story.
        words = [w for w in re.split(r"[^a-z0-9]+", part) if w and not re.search(r"\d{4,}|^[0-9a-f]{8,}$", w)]
        if sum(w.isalpha() for w in words) >= MIN_SLUG_WORDS:
            return " ".join(words)
    return ""


class Stories:
    """Rows joined into stories (union-find over row numbers)."""

    def __init__(self):
        self.parent = []

    def add(self):
        self.parent.append(len(self.parent))
        return len(self.parent) - 1

    def root(self, row):
        parent = self.parent
        while parent[row] != row:
            parent[row] = parent[parent[row]]
            row = parent[row]
        return row

    def join(self, a, b):
        self.parent[self.root(a)] = self.root(b)


def topics(tags):
    """Which topics a row's themes put it in."""
    oil = all(tag in tags for tag in OIL_TAGS)
    gas = all(tag in tags for tag in GAS_TAGS) and any(tag in tags for tag in GAS_MARKET_TAGS)
    return oil, gas


def count_day(path):
    """All unique stories, oil stories and gas stories in one day's file, with articles and rows as diagnostics.

    An article is a distinct address (ignoring http or https and www.). Rows that share an article, or headline words in
    an address, are one story; a story is about a topic if any of its rows carries the topic's tags. Raises Unreadable
    if the file is cut short."""
    stories, first_row, by_slug = Stories(), {}, {}  # first_row: the row each article was first seen in
    counted, oil_rows, gas_rows = [], [], []  # rows with at least one article
    articles = bad_rows = 0
    with open(path, "rb") as file:
        rows = lines(file)
        header = next(rows, b"").decode("utf-8", "replace").split("\t")
        if "THEMES" not in header or "SOURCEURLS" not in header:
            raise Unreadable(f"no THEMES and SOURCEURLS columns in its header: {header[:12]}")
        themes, addresses = header.index("THEMES"), header.index("SOURCEURLS")
        for line in rows:
            cells = line.split(b"\t")
            if len(cells) != len(header):
                bad_rows += 1
                continue
            row, has_articles = stories.add(), False
            for url in cells[addresses].decode("utf-8", "replace").split("<UDIV>"):
                if not url.startswith("http"):
                    continue
                has_articles = True
                # Hashes, not addresses, are kept while the file is read: a collision would merge two articles of
                # 90,000 about once in 10^9 days.
                key = hash(re.sub(r"^https?://(www\.)?|:443", "", url))
                if key in first_row:  # the same article in another row: one story
                    stories.join(row, first_row[key])
                    continue
                first_row[key] = row
                articles += 1
                if headline := slug(url):
                    headline = hash(headline)
                    if headline in by_slug:
                        stories.join(row, by_slug[headline])
                    else:
                        by_slug[headline] = row
            if has_articles:
                counted.append(row)
                oil, gas = topics(set(cells[themes].decode("ascii", "replace").split(";")))
                if oil:
                    oil_rows.append(row)
                if gas:
                    gas_rows.append(row)

    def distinct(rows):
        return len({stories.root(row) for row in rows})

    return {"stories": distinct(counted), "oil": distinct(oil_rows), "gas": distinct(gas_rows), "articles": articles,
            "rows": len(stories.parent), "bad_rows": bad_rows, "read_to_end": True}

