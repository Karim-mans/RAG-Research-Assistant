"""The collectors' HTTP reader: the name each publisher is given, and what is kept of a refusal. The network is faked
below urllib, so redirects and headers are urllib's own; nothing is sent."""

from contextlib import redirect_stdout
from datetime import date
from email.message import Message
from html import escape
import io
import json
from pathlib import Path
import tempfile
import traceback
import unittest
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import AbstractHTTPHandler
from urllib.response import addinfourl

from scripts.ingestion import cli
from scripts.ingestion.common import fetch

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


class FetchTest(unittest.TestCase):
    def setUp(self):
        self.sent = []  # each request's address and the name it was sent under
        self.enterContext(patch.object(AbstractHTTPHandler, "do_open", self.answer))
        self.enterContext(patch("scripts.ingestion.common.time.sleep"))
        self.reply = lambda url, name: (200, {}, b"page")

    def answer(self, connection, request, **options):
        headers = {key.lower(): value for key, value in (request.unredirected_hdrs | request.headers).items()}
        self.sent.append((request.full_url, headers["user-agent"]))
        status, fields, body = self.reply(request.full_url, headers["user-agent"])
        found = Message()
        for key, value in fields.items():
            found[key] = value
        response = addinfourl(io.BytesIO(body), found, request.full_url, status)
        response.msg = {200: "OK", 302: "Found", 403: "Forbidden", 503: "Service Unavailable"}[status]
        return response

    def refused(self, url, body, content_type="text/html", status=403):
        self.reply = lambda *_: (status, {"Content-Type": content_type}, body)
        with self.assertRaises(HTTPError) as raised:
            fetch(url)
        self.assertEqual(raised.exception.code, status)
        return str(raised.exception)


class NameTests(FetchTest):
    def names(self, *urls):
        for url in urls:
            self.assertEqual(fetch(url), b"page")
        return [name for _, name in self.sent]

    def test_eia_is_given_the_name_with_its_link(self):
        self.assertEqual(self.names("https://www.eia.gov/outlooks/steo/", "https://eia.gov/", "https://ir.eia.gov/a",
                                    "https://WWW.EIA.GOV/", API), [LINKED] * 5)

    def test_every_other_publisher_is_given_the_name_as_before(self):
        self.assertEqual(self.names("https://www.ons.gov.uk/", "https://eia.gov.example.org/", "https://noteia.gov/",
                                    "https://example.org/?from=www.eia.gov"), [PLAIN] * 4)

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
        for source in ("eia_news", "eia_steo", "eia_api", "eia_weekly"):
            with self.subTest(source), tempfile.TemporaryDirectory() as folder, \
                    patch.dict("os.environ", {"EIA_API_KEY": KEY}), redirect_stdout(io.StringIO()):
                self.sent.clear()
                with self.assertRaises(Exception) as raised:
                    cli.refresh(source, date(2026, 12, 16), date(2026, 12, 20), Path(folder) / "eia.sqlite3")
                self.assertTrue(self.sent)
                self.assertEqual({name for _, name in self.sent}, {LINKED})
                for url, _ in self.sent:
                    self.assertTrue(urlsplit(url).hostname.endswith("eia.gov"))
                self.assertIn("HTTP Error 403: Forbidden (text/html: Access Denied", str(raised.exception))
                self.assertNotIn(KEY, "".join(traceback.format_exception(raised.exception)))


class RefusalTests(FetchTest):
    def test_the_status_the_type_and_the_start_of_the_page_tell_the_edge_from_the_service(self):
        self.assertEqual(self.refused("https://www.eia.gov/outlooks/", akamai("http://www.eia.gov/outlooks/")),
                         "HTTP Error 403: Forbidden (text/html: Access Denied Access Denied You don't have permission to "
                         'access "[address]" on this server. Reference #18.5e0c1002.1766)')
        body = {"error": {"code": "API_KEY_INVALID", "message": "An invalid api_key was supplied."}}
        self.assertEqual(self.refused(API, json.dumps(body).encode(), "application/json; charset=utf-8"),
                         f"HTTP Error 403: Forbidden (application/json: {json.dumps(body)})")

    def test_a_long_page_keeps_only_its_start_and_an_empty_or_unreadable_one_keeps_the_status(self):
        long = self.refused("https://www.eia.gov/", b"<p>" + b"many words " * 5000 + b"</p>")
        self.assertLess(len(long), 400)
        self.assertIn("many words many", long)
        self.assertEqual(self.refused("https://www.eia.gov/", b""), "HTTP Error 403: Forbidden (text/html)")
        self.assertIn("HTTP Error 403: Forbidden (", self.refused("https://www.eia.gov/", bytes(range(256)) * 9, "image/png"))
        self.assertNotIn("\x1b", self.refused("https://www.eia.gov/", b"a \x1b[31mred\x1b[0m\r\nline", "text/plain"))

    def test_a_request_refused_after_every_retry_says_what_it_was_told_last(self):
        self.assertIn("(text/plain: try later)",
                      self.refused("https://www.eia.gov/", b"try later", "text/plain", status=503))
        self.assertEqual(len(self.sent), 4)

    def test_neither_the_key_nor_the_address_is_kept_however_the_page_repeats_them(self):
        spelled = "".join(f"%{ord(c):02X}" for c in KEY)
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
                    for start in range(len(KEY) - 7):
                        self.assertNotIn(KEY[start:start + 8].lower(), squashed)
                    self.assertNotIn("petroleum", said)
                    self.assertNotIn("api.eia.gov", said)

    def test_a_key_in_the_status_line_or_the_type_is_not_kept(self):
        said = self.refused(API, b"no", f"text/{KEY}")
        self.assertNotIn(KEY, said)
        self.reply = lambda url, _: (302, {"Location": f"ftp-bad://api.eia.gov/?api_key={KEY}"}, b"")
        with self.assertRaises(HTTPError) as raised:  # urllib names the address it will not follow
            fetch(API)
        self.assertNotIn(KEY, str(raised.exception))


if __name__ == "__main__":
    unittest.main()
