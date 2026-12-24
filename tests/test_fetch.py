"""The collectors' HTTP reader: the name each publisher is given, and what is kept of a refusal. The network is faked
below urllib, so redirects and headers are urllib's own; nothing is sent."""

from base64 import b64encode
from contextlib import redirect_stdout, suppress
from datetime import date, datetime, timedelta, timezone
from email.message import Message
from email.utils import format_datetime
from html import escape
from http.client import BadStatusLine, InvalidURL
import io
import json
from pathlib import Path
import tempfile
import traceback
import unittest
from unittest.mock import patch
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import AbstractHTTPHandler
from urllib.response import addinfourl

from scripts.ingestion import cli
from scripts.ingestion.collectors import eia_api, eia_news
from scripts.ingestion.common import LeftAlone, _closed, fetch, limited_waits
from scripts.ingestion.refusals import explain

PLAIN = "MacroEnergyResearchAssistant/0.1"
LINKED = f"{PLAIN} (+https://github.com/Karim-mans/RAG-Research-Assistant)"
KEY = "aB3dE5fG7hJ9kL1mN3pQ5rS7tU9vW1xY3zA5bC7d"
API = f"https://api.eia.gov/v2/petroleum/pri/spt/data/?frequency=daily&start=2026-12-01&api_key={KEY}"


def entities(text):
    """As Akamai writes an address on its page: its punctuation as numeric entities."""
    return "".join(c if c.isalnum() else f"&#{ord(c)};" for c in text)


def akamai(url):
    return (f"<HTML><HEAD>\n<TITLE>Access Denied</TITLE>\n</HEAD><BODY>\n<H1>Access Denied</H1>\n \nYou don't have "
            f'permission to access "{entities(url)}" on this server.<P>\nReference&#32;&#35;18&#46;5e0c1002&#46;1766\n'
            "</BODY>\n</HTML>").encode()


class Trickle(io.BufferedIOBase):
    """A body that arrives a byte at a time."""

    def __init__(self, body):
        self.body = body

    def read1(self, size=-1):
        return self.body.read(1)


class FetchTest(unittest.TestCase):
    def setUp(self):
        self.sent = []  # each request's address and the name it was sent under
        self.enterContext(patch.object(AbstractHTTPHandler, "do_open", self.answer))
        self.enterContext(patch("scripts.ingestion.common.time.sleep"))
        self.reply = lambda url, name: (200, {}, b"page")

    def answer(self, connection, request, **options):
        headers = {key.lower(): value for key, value in (request.headers | request.unredirected_hdrs).items()}
        self.assertEqual(request.timeout, 35)
        self.sent.append((request.full_url, headers["user-agent"]))
        status, fields, body = self.reply(request.full_url, headers["user-agent"])
        found = Message()
        for key, value in fields.items():
            found[key] = value
        response = addinfourl(io.BytesIO(body), found, request.full_url, status)
        response.msg = {200: "OK", 302: "Found", 403: "Forbidden", 404: "Not Found", 408: "Timeout", 429: "Too Many Requests", 500: "Error",
                        502: "Bad Gateway", 504: "Gateway Timeout", 503: "Service Unavailable"}[status]
        return response

    def refused(self, url, body, content_type="text/html", status=403):
        self.reply = lambda *_: (status, {"Content-Type": content_type}, body)
        with self.assertRaises(HTTPError) as raised:
            fetch(url)
        self.assertEqual(raised.exception.code, status)
        return str(raised.exception)


class WaitTests(FetchTest):
    """A site can ask for a wait before the next try. The nightly run, which keeps the Assistant stopped, takes a short
    one and leaves the site alone for a long one."""

    def setUp(self):
        super().setUp()
        self.now, self.slept = 1000.0, []
        self.enterContext(patch("scripts.ingestion.common.time.sleep", self.sleep))
        self.enterContext(patch("scripts.ingestion.common.time.monotonic", lambda: self.now))
        self.enterContext(patch.dict("scripts.ingestion.common._closed", clear=True))

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds

    def busy(self, retry_after, then=b"page", refusals=1):
        """Each address answers 429 with this Retry-After so many times, then the page."""
        asked = {}

        def reply(url, _):
            asked[url] = asked.get(url, 0) + 1
            if asked[url] <= refusals:
                return 429, {"Content-Type": "text/plain"} | ({"Retry-After": retry_after} if retry_after else {}), b"slow down"
            return 200, {}, then
        self.reply = reply

    def test_a_short_wait_is_kept_as_asked(self):
        for asked, waited in (("30", 30), ("120", 120), ("0", 1), (None, 1)):
            with self.subTest(asked):
                self.slept.clear()
                self.busy(asked)
                self.assertEqual(fetch("https://example.org/a"), b"page")
                self.assertEqual(self.slept, [waited])

    def test_a_date_is_a_wait_until_then_and_one_that_cannot_be_read_is_no_wait_asked(self):
        soon = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=60), usegmt=True)
        self.busy(soon)
        self.assertEqual(fetch("https://example.org/a"), b"page")
        self.assertAlmostEqual(self.slept.pop(), 60, delta=3)
        for asked in ("Tue, 01 Dec 2026 00:00:00 -0000", "soon", "\u00b2", "-5"):
            with self.subTest(asked):
                self.slept.clear()
                self.busy(asked)
                self.assertEqual(fetch("https://example.org/a"), b"page")
                self.assertEqual(self.slept, [1])

    def test_a_long_wait_is_not_waited_for_and_the_site_is_left_alone_until_it_is_over(self):
        for asked in ("7200", "9" * 5000, format_datetime(datetime.now(timezone.utc) + timedelta(hours=2), usegmt=True)):
            with self.subTest(asked[:30]):
                self.sent.clear()
                self.busy(asked)
                with self.assertRaisesRegex(LeftAlone, r"HTTP Error 429: .*slow down.*example\.org asked us to wait"):
                    fetch("https://example.org/a")
                with self.assertRaisesRegex(LeftAlone, "example.org asked us to wait"):
                    fetch("https://example.org/b")
                self.assertEqual((self.slept, len(self.sent)), ([], 1))
                _closed.clear()
        self.busy("7200")
        with self.assertRaises(LeftAlone):
            fetch("https://example.org/a")
        self.now += 7201
        self.assertEqual(fetch("https://example.org/a"), b"page")

    def test_a_long_wait_asked_for_at_the_last_try_or_after_a_redirect_is_respected_too(self):
        answers = iter(("1", "1", "1", "7200"))
        self.reply = lambda *_: (429, {"Retry-After": next(answers)}, b"slow down")
        for _ in range(2):
            with self.assertRaisesRegex(LeftAlone, "example.org asked us to wait"):
                fetch("https://example.org/a")
        self.assertEqual(len(self.sent), 4)
        self.reply = lambda url, _: (302, {"Location": "https://busy.example/b"}, b"") if "start" in url else \
            (429, {"Retry-After": "121"}, b"slow down")
        for url in ("https://start.example/a", "https://start.example/c", "https://busy.example/b"):
            with self.assertRaisesRegex(LeftAlone, "busy.example asked us to wait 3 minutes"):
                fetch(url)
        self.assertEqual(len(self.sent), 6)

    def test_ordinary_tries_are_as_before(self):
        for status in (408, 429, 500, 502, 503, 504):
            with self.subTest(status):
                self.slept.clear()
                self.refused("https://example.org/", b"later", "text/plain", status=status)
                self.assertEqual(self.slept, [1, 2, 4])

    def test_another_site_is_asked_as_usual(self):
        self.busy("7200")
        with self.assertRaises(LeftAlone):
            fetch("https://example.org/a")
        self.reply = lambda *_: (200, {}, b"page")
        self.assertEqual(fetch("https://example.com/a"), b"page")

    def test_a_source_s_waits_are_limited_together_and_the_next_source_starts_afresh(self):
        self.busy("100")

        def collect(host):
            with limited_waits():
                for number in range(50):
                    fetch(f"https://{host}/{number}")
        for host in ("example.org", "example.com"):
            self.slept.clear()
            self.sent.clear()
            with self.assertRaisesRegex(LeftAlone, "10 minutes"):
                collect(host)
            self.assertEqual(self.slept, [100] * 6)
            self.assertEqual(len(self.sent), 13)  # each page twice, and the seventh, whose wait would pass the limit, once

    def test_after_its_waits_are_used_up_a_source_that_carries_on_asks_nothing(self):
        self.busy("100")
        with limited_waits():
            failed = 0
            for number in range(50):
                try:
                    fetch(f"https://example.org/{number}")
                except LeftAlone:
                    failed += 1
        self.assertEqual((failed, len(self.sent)), (44, 13))

    def test_the_waits_after_lost_connections_count_too(self):
        def lost(*_):
            raise ConnectionResetError("reset")
        self.reply = lost
        with limited_waits(), self.assertRaisesRegex(LeftAlone, "reset"):
            for _ in range(200):
                with suppress(ConnectionResetError):
                    fetch("https://example.org/a")
        self.assertLessEqual(sum(self.slept), 600)

    def test_a_lost_connection_s_message_leaves_the_key_out(self):
        def lost(*_):
            raise ConnectionResetError(f"lost {API}")
        self.reply = lost
        with patch("scripts.ingestion.common.ALL_WAITS", 0), self.assertRaises(LeftAlone) as raised:
            fetch(API)
        self.assertNotIn(KEY, "".join(traceback.format_exception(raised.exception)))

    def test_a_collection_s_waits_count_together(self):
        def collect(run):
            for number in range(50):
                run.read(f"https://example.org/{number}")
        self.busy("100")
        with tempfile.TemporaryDirectory() as folder, patch.object(eia_news, "collect", collect), \
                redirect_stdout(io.StringIO()):
            for _ in range(2):  # each collection has its own
                self.busy("100")
                self.slept.clear()
                with self.assertRaisesRegex(LeftAlone, "10 minutes allowed for a source"):
                    cli.refresh("eia_news", date(2026, 12, 16), date(2026, 12, 20), Path(folder) / "eia.sqlite3")
                self.assertEqual(self.slept, [100] * 6)

    def test_a_night_loses_only_the_source_that_was_asked_to_wait_and_records_why(self):
        self.busy("7200")
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", {"EIA_API_KEY": KEY}), \
                redirect_stdout(io.StringIO()):
            for source, host in (("eia_api", "api.eia.gov"), ("eia_news", "www.eia.gov")):
                with self.subTest(source):
                    self.sent.clear()
                    with self.assertRaises(RuntimeError) as raised:
                        cli.refresh(source, date(2026, 12, 16), date(2026, 12, 20), Path(folder) / "eia.sqlite3")
                    self.assertIn(f"{host} asked us to wait 120 minutes", str(raised.exception))
                    self.assertEqual(len(self.sent), 1)
                    self.assertNotIn(KEY, "".join(traceback.format_exception(raised.exception)))
        self.assertEqual(self.slept, [])


class NameTests(FetchTest):
    def names(self, *urls):
        for url in urls:
            self.assertEqual(fetch(url), b"page")
        return [name for _, name in self.sent]

    def test_eia_is_given_the_name_with_its_link(self):
        self.assertEqual(self.names("https://www.eia.gov/outlooks/steo/", "https://eia.gov/", "https://ir.eia.gov/a",
                                    "https://WWW.EIA.GOV/", "http://www.eia.gov/", API), [LINKED] * 6)

    def test_every_other_publisher_is_given_the_name_as_before(self):
        self.assertEqual(self.names("https://www.ons.gov.uk/", "https://eia.gov.example.org/", "https://noteia.gov/",
                                    "https://example.org/?from=www.eia.gov", "http://example.org/"), [PLAIN] * 5)

    def test_a_redirect_is_followed_under_the_name_for_where_it_leads(self):
        for start, end, names in (
                ("https://www.eia.gov/a", "https://ir.eia.gov/b", [LINKED, LINKED]),
                ("https://www.eia.gov/a", "https://example.org/b", [LINKED, PLAIN]),
                ("https://example.org/a", "https://www.eia.gov/b", [PLAIN, LINKED])):
            with self.subTest(start=start, end=end):
                self.sent.clear()
                self.reply = lambda url, _, start=start, end=end: \
                    (302, {"Location": end}, b"") if url == start else (200, {}, b"page")
                self.assertEqual(fetch(start), b"page")
                self.assertEqual(self.sent, list(zip((start, end), names, strict=True)))

    def test_every_eia_collector_reads_through_it_and_reports_the_refusal(self):
        self.reply = lambda url, _: (403, {"Content-Type": "text/html"}, akamai(url))
        for source in ("eia_news", "eia_steo", "eia_api", "eia_gas_storage", "eia_petroleum"):
            with self.subTest(source), tempfile.TemporaryDirectory() as folder, \
                    patch.dict("os.environ", {"EIA_API_KEY": KEY}), redirect_stdout(io.StringIO()):
                self.sent.clear()
                with self.assertRaises(Exception) as raised:
                    cli.refresh(source, date(2026, 12, 16), date(2026, 12, 20), Path(folder) / "eia.sqlite3")
                self.assertTrue(self.sent)
                self.assertEqual({name for _, name in self.sent}, {LINKED})
                for url, _ in self.sent:
                    self.assertTrue(urlsplit(url).hostname.endswith("eia.gov"))
                self.assertIn("HTTP Error 403: Forbidden (text/html: Access Denied Access Denied You don't", str(raised.exception))
                self.assertNotIn(KEY, "".join(traceback.format_exception(raised.exception)))


class RefusalTests(FetchTest):
    def test_the_status_the_type_and_the_start_of_the_page_tell_the_edge_from_the_service(self):
        self.assertEqual(self.refused("https://www.eia.gov/outlooks/", akamai("http://www.eia.gov/outlooks/")),
                         "HTTP Error 403: Forbidden (text/html: Access Denied Access Denied You don't have permission to "
                         'access "[address]" on this server. Reference #18.5e0c1002.1766)')
        body = {"error": {"code": "API_KEY_INVALID", "message": "An invalid api_key was supplied."}}
        self.assertEqual(self.refused(API, json.dumps(body).encode(), "application/json; charset=utf-8"),
                         "HTTP Error 403: Forbidden (application/json: error code API_KEY_INVALID message An invalid "
                         "api_key was supplied)")
        self.assertEqual(self.refused(API, akamai(API)),
                         "HTTP Error 403: Forbidden (text/html: Access Denied Access Denied You don't have permission to "
                         "access on this server Reference)")

    def test_a_page_that_cannot_be_read_never_hides_the_refusal(self):
        hostile = b"&#" + b"9" * 5000 + b";"  # Python refuses to read so long a number
        for body in (hostile, b"&amp;" + hostile[1:]):
            for content_type in ("text/plain", "text/html", "application/json"):
                self.assertIn("HTTP Error 404: ", self.refused("https://www.eia.gov/", body, content_type, status=404))

    def test_a_page_that_trickles_in_is_not_waited_for(self):
        body = io.BytesIO(b"Access Denied " * 500)
        clock = iter(range(1000))
        with patch("scripts.ingestion.refusals.time.monotonic", lambda: next(clock)):
            error = HTTPError("https://www.eia.gov/", 403, "Forbidden", {}, Trickle(body))
            explain(error, "https://www.eia.gov/")
        self.assertLess(body.tell(), 20)
        self.assertIn("Access De", str(error))

    def test_a_long_page_keeps_only_its_start_and_an_empty_or_unreadable_one_keeps_the_status(self):
        long = self.refused("https://www.eia.gov/", b"<p>" + b"many words " * 5000 + b"</p>")
        self.assertLess(len(long), 400)
        self.assertIn("many words many", long)
        styled = b"<title>Access Denied</title><style>" + b"x" * 200_000
        self.assertEqual(self.refused("https://www.eia.gov/", styled, "Text/HTML"),
                         "HTTP Error 403: Forbidden (text/html: Access Denied)")
        self.assertIn("No oil results", self.refused("https://www.eia.gov/?keyword=oil", b"No oil results", "text/plain"))
        self.assertEqual(self.refused("https://www.eia.gov/", b""), "HTTP Error 403: Forbidden (text/html)")
        self.assertIn("HTTP Error 403: Forbidden (", self.refused("https://www.eia.gov/", bytes(range(256)) * 9, "image/png"))
        self.assertNotIn("\x1b", self.refused("https://www.eia.gov/", b"a \x1b[31mred\x1b[0m\r\nline", "text/plain"))

    def test_a_request_refused_after_every_retry_says_what_it_was_told_last(self):
        self.assertIn("(text/plain: try later)",
                      self.refused("https://www.eia.gov/", b"try later", "text/plain", status=503))
        self.assertEqual(len(self.sent), 4)

    def test_neither_the_key_nor_the_address_is_kept_however_the_page_repeats_them(self):
        spelled = deep = "".join(f"%{ord(c):02X}" for c in KEY)
        for _ in range(4):
            deep = quote(deep)
        pages = {
            "Akamai's": akamai(API), "as it was sent": API.encode(), "escaped": escape(API).encode(),
            "percent-encoded": quote(API, safe="").encode(), "twice": quote(quote(API, safe=""), safe="").encode(),
            "path only": f"No access to {API.removeprefix('https://api.eia.gov')} here".encode(),
            "key alone": f"The key {KEY} is not valid".encode(), "other case": f"Key {KEY.upper()} refused".encode(),
            "key spelled out": f"Key {spelled} refused".encode(),
            "key in entities": ("Key " + "".join(f"&#{ord(c)};" for c in KEY)).encode(),
            "in JSON": json.dumps({"request": {"params": {"api_key": KEY}}, "url": API}).encode(),
            "JSON escapes": json.dumps({"url": API}).replace("/", "\\/").replace("&", "\\u0026").encode(),
            "broken up": f"<p>Key {KEY[:20]}<wbr>{KEY[20:]} refused</p>".encode(),
            "in groups": ("Key " + "-".join(KEY[i:i + 5] for i in range(0, 40, 5))).encode(),
            "only its start": f"Key {KEY[:12]}... refused".encode(),
            "backwards": f"Key {KEY[::-1]} refused".encode(), "hex": f"Key {KEY.encode().hex()} refused".encode(),
            "base64": b"Key " + b64encode(KEY.encode()), "base64 address": b"At " + b64encode(API.encode()),
            "u escapes": "".join(f"\\u{ord(c):04x}" for c in KEY).encode(),
            "x escapes": "".join(f"\\x{ord(c):02x}" for c in KEY).encode(),
            "full width": "".join(chr(ord(c) + 0xFEE0) for c in KEY).encode(),
            "in pieces": " zz ".join(KEY[i:i + 7] for i in range(0, 40, 7)).encode(),
            "encoded five times": deep.encode(), "letter by letter": " ".join(KEY).encode(),
            "a list of letters": json.dumps(list(KEY)).encode(),
        }
        # The page is cut in the middle of the key, wherever the cut falls.
        pages |= {f"cut {n}": b"<!--" + b"x" * n + b"-->Key " + KEY.encode() for n in range(65490, 65540, 3)}
        pages |= {f"shortened {n}": b"w" * n + b" " + KEY.encode() for n in range(255, 305, 3)}
        for name, page in pages.items():
            for content_type in ("text/html", "application/json", "text/plain"):
                with self.subTest(name, content_type=content_type):
                    said = self.refused(API, page, content_type)
                    self.assertTrue(said.startswith("HTTP Error 403: Forbidden ("), said)
                    squashed = "".join(filter(str.isalnum, said)).lower()
                    self.assertNotIn("".join(filter(str.isalpha, KEY)).lower(), squashed)
                    for start in range(len(KEY) - 7):
                        self.assertNotIn(KEY[start:start + 8].lower(), squashed)
                    self.assertNotRegex(said.split("(", 1)[1].split(":", 1)[-1], r"\d|%|\\\\")  # no other spelling of it either
                    self.assertNotIn("petroleum", said)
                    self.assertNotIn("api.eia.gov", said)

    def test_a_key_that_reads_as_a_word_is_not_kept_either(self):
        key = "qwertyuiopasdfghjklzxcvbnm"
        for page in (key, key.upper(), f"Key {key[:12]}", f"Key {key[:4]} {key[4:9]}"):
            with self.subTest(page):
                self.assertEqual(self.refused(f"https://api.eia.gov/v2/?api_key={key}", page.encode(), "text/plain"),
                                 "HTTP Error 403: Forbidden (text/plain: left out, since it repeats the request's key)")

    def test_an_address_without_a_key_is_left_out_as_a_page_may_write_it(self):
        address = "https://www.eia.gov/todayinenergy/detail.php?id=1"
        for spelled in (address, quote(address, safe=""), quote(quote(address, safe=""), safe=""), escape(entities(address)),
                        address.replace("/", "\\/"), "/todayinenergy/detail.php?id=1"):
            with self.subTest(spelled):
                self.assertEqual(self.refused(address, f"No access to {spelled} now".encode(), "text/plain"),
                                 "HTTP Error 403: Forbidden (text/plain: No access to [address] now)")

    def test_a_key_in_the_status_line_or_the_type_is_not_kept(self):
        self.assertEqual(self.refused(API, b"no", f"text/{KEY}"), "HTTP Error 403: Forbidden (another type: no)")
        self.reply = lambda url, _: (302, {"Location": f"ftp-bad://api.eia.gov/?api_key={KEY}"}, b"")
        with self.assertRaises(HTTPError) as raised:  # urllib names the address it will not follow
            fetch(API)
        self.assertNotIn(KEY, str(raised.exception))

    def test_no_other_failure_of_the_data_api_names_the_key_or_most_of_it(self):
        for error in (BadStatusLine(f"XX {KEY[:-1]}"), InvalidURL(f"nonnumeric port: '{KEY[:-1]}'"),
                      OSError(f"could not open {quote(API)}"), URLError("[Errno 111] Connection refused")):
            def read(url, error=error):
                raise error
            with self.subTest(error=error), self.assertRaises(RuntimeError) as raised:
                eia_api.download(read, "petroleum/pri/spt/data/?frequency=daily", KEY)
            said = "".join(traceback.format_exception(raised.exception))
            self.assertNotIn(KEY[:8], said)
            self.assertIn(type(error).__name__, said)
        self.assertIn("Connection refused", said)


if __name__ == "__main__":
    unittest.main()
