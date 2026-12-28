"""The web server's own settings (deploy/Caddyfile), run for real in a container with no API beside it. It needs
Docker and, the first time, the Caddy image, so the offline suite leaves it out by its name. Run it by hand, as CI does:
python -m unittest tests.web_server_container
"""

import http.client
import json
from pathlib import Path
import re
import subprocess
import tempfile
import time
import unittest
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
IMAGE = re.search(r"^FROM (caddy:\S+)", (ROOT / "deploy" / "proxy.Dockerfile").read_text(), re.M).group(1)
VERSION = "daily-20261220T033000Z-0123456789ab"
FORECASTS = f"/api/forecasts/{VERSION}/"


def docker(*args):
    return subprocess.run(["docker", *args], check=True, capture_output=True, text=True).stdout.strip()


class WebServer(unittest.TestCase):
    """The web server in its container, on a network of its own with no API."""

    @classmethod
    def setUpClass(cls):
        cls.folder = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.public = cls.folder / "public"
        files = cls.public / "forecasts" / VERSION
        files.mkdir(parents=True)
        (cls.public / "forecasts" / "current.json").write_text(json.dumps({"version": VERSION}))
        # What a publish that is still copying, or was killed, has there.
        (cls.public / "forecasts" / ".new").mkdir()
        (cls.public / "forecasts" / ".new" / "index.json").write_text("private")
        (cls.public / "forecasts" / "index.json").write_text("private")
        (cls.folder / "site").mkdir()
        (cls.folder / "site" / "index.html").write_text("<div id=root></div>")
        for name in ("index.json", "cards.json", "documents.json", "news.json", "inflation.json", "rates.json", "forecasters.json", "series.json",
                     "sections.json", "events.json", "NGHHUUS.json", "report_2026_03.json"):
            (files / name).write_text(json.dumps({"file": name}))
        # Never put there by the publish step; here to show that the pattern refuses them even so.
        for name in ("manifest.json", "forecast-passages.json", "index.passages.sqlite3", "report_2026_13.json"):
            (files / name).write_text("private")
        (cls.public / "eia.sqlite3").write_text("private")
        briefings = cls.public / "briefings"
        briefings.mkdir()
        (briefings / "index.json").write_text(json.dumps({"briefings": [{"date": "2026-12-14"}]}))
        (briefings / "2026-12-14.json").write_text(json.dumps({"date": "2026-12-14"}))
        (briefings / "2026-12-14.v1.json").write_text(json.dumps({"date": "2026-12-14", "version": 1}))
        (briefings / "history").mkdir()  # where the store keeps versions; the public copy never has it
        (briefings / "history" / "2026-12-14.v1.json").write_text("private")
        # Never put there by the publish step either: a half-written copy and a stray folder.
        (briefings / ".2026-12-14.json").write_text("private")
        (briefings / "drafts").mkdir()
        (briefings / "drafts" / "daily.json").write_text("private")
        cls.network = docker("network", "create", f"web-server-{uuid4().hex[:8]}")
        cls.addClassCleanup(docker, "network", "rm", cls.network)
        cls.server = server = docker("run", "--detach", "--network", cls.network, "--publish", "127.0.0.1::80",
                        "--volume", f"{ROOT / 'deploy' / 'Caddyfile'}:/etc/caddy/Caddyfile:ro",
                        "--volume", f"{cls.folder / 'site'}:/srv/site:ro",
                        "--volume", f"{cls.public}:/srv/public:ro", IMAGE)
        cls.addClassCleanup(docker, "rm", "--force", server)
        cls.port = int(docker("port", server, "80").splitlines()[0].rsplit(":", 1)[1])
        for _ in range(100):
            try:
                cls.ask("/")
                break
            except OSError:
                time.sleep(0.1)

    @classmethod
    def start_api(cls, *respond):
        """An API beside the web server, which gives every request the reply `caddy respond` is told to."""
        api = docker("run", "--detach", "--network", cls.network, "--network-alias", "api", IMAGE,
                     "caddy", "respond", "--listen", ":8000", *respond)
        cls.addClassCleanup(docker, "rm", "--force", api)
        for _ in range(100):
            if cls.ask("/api/health")[0] != 502:
                break
            time.sleep(0.1)

    @classmethod
    def ask(cls, path, method="GET", body=None):
        """(status, headers, text) for a path sent exactly as written, dots and all."""
        connection = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=20)
        try:
            connection.request(method, path, body)
            response = connection.getresponse()
            return response.status, response.headers, response.read().decode()
        finally:
            connection.close()

    def seen(self, path, reply):
        """What the server answered, and whether the nightly run's mark was there: for a failure's message, so an
        intermittent one says what it saw."""
        status, headers, text = reply
        return (f"{path}: {status}, Content-Type {headers.get('Content-Type')}, Cache-Control "
                f"{headers.get('Cache-Control')}, mark {'present' if (self.public / 'paused').exists() else 'absent'}, "
                f"body {text[:300]!r}")

    def nightly_run(self, returns="05:05 UTC"):
        """What daily.sh leaves in the public folder while it has stopped the API."""
        marker = self.public / "paused"
        marker.write_text(returns + "\n")
        self.addCleanup(self.seen_inside, False)
        self.addCleanup(marker.unlink)
        self.seen_inside(True)

    def seen_inside(self, present):
        """Wait until the server's container sees the mark as written or removed. Docker Desktop's shared folders on a
        Mac can take some tens of milliseconds to pass a change on, and a request sent before then gets the plain
        answer."""
        for _ in range(50):
            found = subprocess.run(["docker", "exec", self.server, "test", "-f", "/srv/public/paused"],
                                   check=False).returncode == 0
            if found == present:
                return
            time.sleep(0.05)
        self.fail(f"the server's container still {'lacks' if present else 'has'} the nightly run's mark after 2.5 s")


class WithoutApiTests(WebServer):
    def test_the_public_files_are_served_without_the_api(self):
        for name in ("index.json", "cards.json", "documents.json", "news.json", "inflation.json", "rates.json", "forecasters.json", "series.json",
                     "sections.json", "events.json", "NGHHUUS.json", "report_2026_03.json"):
            status, headers, text = self.ask(FORECASTS + name)
            self.assertEqual((status, json.loads(text)), (200, {"file": name}))
            self.assertEqual(headers["Cache-Control"], "no-cache")
            self.assertEqual(headers["Content-Type"], "application/json")
            self.assertEqual(self.ask(FORECASTS + name, "HEAD")[0], 200)

    def test_the_pointer_is_served_and_never_kept_by_a_browser(self):
        status, headers, text = self.ask("/api/forecasts/current.json")
        self.assertEqual((status, json.loads(text)), (200, {"version": VERSION}))
        self.assertEqual(headers["Cache-Control"], "no-store")

    def test_the_status_of_the_last_run_and_the_headlines_are_served_afresh_and_only_at_their_own_address(self):
        for name in ("status.json", "headlines.json", "news-attention.json"):
            self.assertEqual(self.ask(f"/api/{name}")[0], 404)  # before the first nightly run or publish
            beside = self.public / name
            beside.write_text('{"sections": {}}')
            self.addCleanup(beside.unlink)
            for method in ("GET", "HEAD"):
                status, headers, _ = self.ask(f"/api/{name}", method)
                self.assertEqual((status, headers["Cache-Control"], headers["Content-Type"]),
                                 (200, "no-store", "application/json"))
            self.assertEqual(json.loads(self.ask(f"/api/{name}")[2]), {"sections": {}})
            self.assertEqual(self.ask(f"/api/forecasts/{name}")[0], 404)

    def test_a_publication_made_while_the_server_runs_is_served_beside_the_one_before(self):
        forecasts = self.public / "forecasts"
        (forecasts / "next-1").mkdir()
        (forecasts / "next-1" / "index.json").write_text('{"file": "next"}')
        staged = forecasts / ".pointer"
        staged.write_text('{"version": "next-1"}')
        staged.replace(forecasts / "current.json")
        self.assertEqual(json.loads(self.ask("/api/forecasts/current.json")[2]), {"version": "next-1"})
        self.assertEqual(json.loads(self.ask("/api/forecasts/next-1/index.json")[2]), {"file": "next"})
        self.assertEqual(json.loads(self.ask(FORECASTS + "index.json")[2]), {"file": "index.json"})
        staged.write_text(json.dumps({"version": VERSION}))
        staged.replace(forecasts / "current.json")

    def test_every_other_name_and_path_trick_is_not_found_with_or_without_the_nightly_run(self):
        tricks = ["manifest.json", "forecast-passages.json", "index.passages.sqlite3", "report_2026_13.json", "",
                  "nghhuus.json", "BREPUUS.json", "../eia.sqlite3", "%2e%2e/eia.sqlite3", "..%2feia.sqlite3",
                  "index.json/../../eia.sqlite3", "index.json%00", "index.json%0a", "./manifest.json",
                  "../../../etc/passwd", "../../paused", "../index.json", "../.new/index.json", "../%2enew/index.json",
                  "../gone/index.json", "../current.json/index.json"]
        for running in (False, True):
            if running:
                self.nightly_run()
            for name in tricks:
                with self.subTest(name=name, running=running):
                    status, _, text = self.ask(FORECASTS + name)
                    self.assertNotIn("private", text)
                    self.assertNotIn("root:", text)
                    self.assertEqual(status, 404)

    def test_published_briefings_open_without_the_api_and_every_other_name_is_not_found(self):
        for name, content in (("index.json", {"briefings": [{"date": "2026-12-14"}]}),
                              ("2026-12-14.json", {"date": "2026-12-14"}),
                              ("2026-12-14.v1.json", {"date": "2026-12-14", "version": 1})):
            status, headers, text = self.ask(f"/api/briefings/{name}")
            self.assertEqual((status, json.loads(text), headers["Cache-Control"]), (200, content, "no-cache"))
        never = self.ask("/api/briefings/1999-01-01.json")[:1]
        self.assertEqual(never, (404,))
        for name in (".2026-12-14.json", "drafts/daily.json", "drafts", "2026-12-14", "2026-12-14.json.partial",
                     "../eia.sqlite3", "%2e%2e/eia.sqlite3", "..%2fdrafts/daily.json", "../forecasts/current.json",
                     "2026-12-14.json/../drafts/daily.json", "", "2026-12-14.v0.json", "2026-12-14.v01.json",
                     "2026-12-14.v.json", "2026-12-14.v1.json.partial", "history/2026-12-14.v1.json"):
            with self.subTest(name=name):
                status, _, text = self.ask(f"/api/briefings/{name}")
                self.assertEqual(status, 404)
                self.assertNotIn("private", text)

    def test_the_public_folder_is_reachable_by_no_other_address(self):
        for path in ("/paused", "/public/paused", "/forecasts/manifest.json", "/eia.sqlite3", "/../public/eia.sqlite3"):
            self.assertNotIn("private", self.ask(path)[2])

    def test_an_unreachable_api_is_an_error_outside_the_nightly_run(self):
        for path in ("/api/investigations", "/mcp"):
            reply = self.ask(path)
            status, _, text = reply
            self.assertEqual(status, 502, self.seen(path, reply))
            self.assertNotIn("paused", text, self.seen(path, reply))

    def test_during_the_nightly_run_the_api_addresses_say_they_are_paused_and_until_when(self):
        self.nightly_run()
        for method, path in (("GET", "/api/answers"), ("GET", "/api/answers/some-id"), ("POST", "/api/questions"),
                             ("POST", "/api/investigations")):
            answer = self.ask(path, method, "{}" if method == "POST" else None)
            status, headers, text = answer
            seen = self.seen(f"{method} {path}", answer)
            self.assertEqual(status, 503, seen)
            self.assertEqual(headers["Content-Type"], "application/json", seen)
            self.assertEqual(headers["Cache-Control"], "no-store", seen)
            reply = json.loads(text)
            self.assertEqual(reply["status"], "paused", seen)
            self.assertIn("nightly update", reply["message"], seen)
            self.assertIn("05:05 UTC", reply["message"], seen)
        self.assertEqual(self.ask("/ask")[0], 200)

    def test_an_mcp_caller_reads_the_same_message_as_a_json_rpc_error(self):
        self.nightly_run()
        answer = self.ask("/mcp", "POST", '{"jsonrpc":"2.0","id":7,"method":"tools/list"}')
        status, headers, text = answer
        seen = self.seen("POST /mcp", answer)
        self.assertEqual((status, headers["Content-Type"]), (503, "application/json"), seen)
        reply = json.loads(text)
        self.assertEqual((reply["jsonrpc"], reply["id"]), ("2.0", None), seen)
        self.assertIsInstance(reply["error"]["code"], int, seen)
        self.assertIn("paused for the nightly update", reply["error"]["message"], seen)
        self.assertIn("05:05 UTC", reply["error"]["message"], seen)


class RunningApiTests(WebServer):
    """With an API that answers, everything it says is passed on, even with the nightly run's mark left behind."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.start_api("--status", "503", '{"status":"busy"}')

    def test_the_apis_own_replies_pass_through(self):
        self.nightly_run()
        reply = self.ask("/api/health")
        self.assertEqual(reply[::2], (503, '{"status":"busy"}'), self.seen("/api/health", reply))


class RequestSizeTests(WebServer):
    """With an API that reads each request and sends its body back."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.start_api("{http.request.body}")

    def test_a_request_the_size_of_a_question_reaches_the_api_whole(self):
        for path in ("/api/questions", "/mcp"):
            body = "a" * 60_000
            self.assertEqual(self.ask(path, "POST", body)[::2], (200, body))

    def test_a_larger_request_is_refused_before_the_api_holds_it(self):
        # With its length given, and sent in pieces without one.
        for path in ("/api/questions", "/api/runs/some-id/feedback", "/mcp"):
            # Small enough for the server to read what is left of it, so that its reply always arrives.
            for body in ("a" * 100_000, (b"a" * 25_000 for _ in range(4))):
                with self.subTest(path=path, body=type(body).__name__):
                    reply = self.ask(path, "POST", body)
                    status, headers, text = reply
                    self.assertEqual((status, headers["Content-Type"]), (413, "application/json"), self.seen(path, reply))
                    self.assertIn("too long", json.loads(text)["message"])


if __name__ == "__main__":
    unittest.main()
