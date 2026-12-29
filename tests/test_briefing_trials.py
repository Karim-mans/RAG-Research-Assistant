"""Trials (scripts/briefing/trials.py) on the password-protected dashboard, Karim's marks, the publishing command, and
that no trial can be reached from outside.

The nights are real daily runs with the fake briefing models of tests/test_briefing_night.py; the API is the site's own
(create_app, as the server starts it). The dashboard page itself is tested in web/src/DashboardPage.test.tsx."""

from datetime import date
import io
import json
from pathlib import Path
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from api.dashboard import PASSWORD_HEADER
from scripts.briefing import money, night, published, publishing, trials
from api.mcp import Refused, archive_reading
from scripts.deploy import briefing_ready, bundle
from scripts.daily import report
from scripts.deploy.cli import main
from scripts.retrieval.keyword import search_bm25
from tests import test_daily_run
from tests.test_briefing_night import Model, failing_models, fake_models, items, repair
from tests.test_briefing_pages import GUESSES
from tests.test_briefing_what_is_new import Nights, article

PASSWORD = "test-dashboard-password"
SENTENCE = b"PRIVATE DRAFT SENTENCE"
NEVER = "1999-01-01"


def dropping_models(index, withheld, spend):
    """fake_models whose writer adds an item no claim supports, which its repair does not mend."""
    models, false = fake_models(index, withheld, spend), "Henry Hub prices fell by 5%."
    return night.Models(models.name, models.pick, Model(items(("pick-1", [(false, ["claim-1-1"])]))), models.research,
                        models.check, Model(repair(false)))


class TrialsTest(Nights):
    api = test_daily_run.DailyRunTest.api

    def run_night(self, make_models, day=14):
        self.collectors.articles = [article(date(2026, 12, day - 1), str(day), "Henry Hub prices rose.")]
        return self.night(day, briefing_models=make_models)

    def store(self):
        return self.paths.archive.parent / "briefings"

    def dashboard(self, client):
        reply = client.get("/api/dashboard", headers={PASSWORD_HEADER: PASSWORD})
        self.assertEqual(reply.status_code, 200, reply.text)
        return reply.json()["briefings"]

    def mark(self, client, night, password=PASSWORD, **body):
        return client.post(f"/api/dashboard/briefings/{night}/mark", json=body,
                           headers={PASSWORD_HEADER: password} if password else {})

    def test_each_trial_shows_its_briefing_sources_choices_and_cost_and_takes_a_mark(self):
        self.night(13)
        failed = self.run_night(failing_models)
        record = self.run_night(fake_models, day=15)
        client = self.api(PASSWORD)
        shown = self.dashboard(client)
        self.assertEqual(shown["publishing"], "off")
        newest, older = shown["trials"][:2]
        self.assertEqual((newest["night"], newest["day"], newest["state"]), (record["version"], "2026-12-15", "drafted"))
        self.assertEqual(older["night"], failed["version"])
        self.assertEqual((older["state"], older["failed_in"], older["briefing"]), ("failed", "picking", None))
        self.assertIn("the picking model is down", older["error"])
        # The briefing as it would be published, with its quotes and sources.
        (item,) = newest["briefing"]["items"]
        self.assertEqual(item["sentences"][0]["text"], "PRIVATE DRAFT SENTENCE: Henry Hub prices rose.")
        (citation,) = item["claims"]["claim-1-1"]["citations"]
        self.assertEqual(citation["quote"], "Henry Hub prices rose.")
        (document,) = newest["briefing"]["documents"].values()
        self.assertTrue(document["content_hash"])  # a reference and its hash, not a copy of the text
        # What was considered, picked and dropped, and the cost.
        self.assertEqual([each["title"] for each in newest["considered"]["documents"]], [document["title"], "Article 14"])
        self.assertEqual([each["id"] for each in newest["picked"]], ["pick-1"])
        self.assertEqual(newest["dropped"], [])
        self.assertEqual(newest["cost"]["cap"], money.CAP)
        self.assertIsNotNone(newest["cost"]["dollars"])
        self.assertEqual((newest["publishing"], newest["published"], newest["mark"]), ("off", False, None))
        # Karim's mark, kept in the private store and shown with the trial; marking again replaces it.
        self.assertEqual(self.mark(client, record["version"], good=True, reason="Clear.").status_code, 200)
        reply = self.mark(client, record["version"], good=False, reason="  Too vague on the date. ")
        self.assertEqual(reply.json()["mark"]["reason"], "Too vague on the date.")
        self.assertEqual(self.dashboard(client)["trials"][0]["mark"]["good"], False)
        self.assertTrue((self.store() / "marks" / f"{record['version']}.json").is_file())
        for root in (self.paths.bundle_root, self.paths.public):
            self.assertFalse([path for path in Path(root).rglob("*") if b"Too vague" in _bytes(path)])

    def test_a_night_whose_check_dropped_an_item_shows_what_it_said_and_why(self):
        """The draft is the one the night itself saved, so what it saves and what the dashboard reads agree."""
        self.night(13)
        record = self.run_night(dropping_models)
        [shown] = [each for each in self.dashboard(self.api(PASSWORD))["trials"] if each["night"] == record["version"]]
        self.assertEqual(shown["state"], "all_dropped")
        [dropped] = shown["dropped"]
        self.assertEqual((dropped["stage"], dropped["what"], dropped["sentences"]),
                         ("checking", "pick-1", ["Henry Hub prices fell by 5%."]))
        self.assertIn("5%", dropped["reason"])

    def test_a_mark_needs_a_yes_or_no_a_reason_and_a_night_that_had_a_trial(self):
        self.night(13)
        record = self.run_night(fake_models)
        client = self.api(PASSWORD)
        for body in ({"good": True}, {"good": True, "reason": " "}, {"good": "yes", "reason": "Fine."},
                     {"good": True, "reason": "x" * 2001}):
            with self.subTest(body=body):
                self.assertEqual(self.mark(client, record["version"], **body).status_code, 422)
        reply = client.post(f"/api/dashboard/briefings/{record['version']}/mark", content=b"[1]",
                            headers={PASSWORD_HEADER: PASSWORD})
        self.assertEqual(reply.status_code, 422)
        for made_up in ("daily-19990101T033000Z", "..%2Fnights%2Fx", "nights"):
            with self.subTest(night=made_up):
                self.assertEqual(self.mark(client, made_up, good=True, reason="Fine.").status_code, 404)
        self.assertFalse((self.store() / "marks").exists())

    def test_without_the_password_a_trial_answers_exactly_as_a_night_that_never_existed(self):
        self.night(13)
        record = self.run_night(fake_models)
        draft = json.loads((self.store() / "drafts" / f"{record['version']}.json").read_text())
        research_runs = [Path(each["run"]).stem for each in draft["research"] if each.get("run")]
        self.assertTrue(research_runs)
        client = self.api(PASSWORD)
        never_night = "daily-19990101T033000Z"

        def same(path, made_up, method="get", **options):
            reply = getattr(client, method)(path, **options)
            never = getattr(client, method)(made_up, **options)
            self.assertEqual((reply.status_code, reply.content.replace(path.rsplit("/", 1)[-1].encode(), b"ID")),
                             (never.status_code, never.content.replace(made_up.rsplit("/", 1)[-1].encode(), b"ID")),
                             path)
            self.assertNotIn(SENTENCE, reply.content, path)

        # Guessed addresses and direct files: the day's address, the night's name, the private store's files.
        for guess in (*GUESSES, f"{record['version']}.json", f"drafts/{record['version']}.json",
                      f"../briefings/drafts/{record['version']}.json"):
            same(f"/api/briefings/{guess}", f"/api/briefings/{NEVER}.json")
        # The list.
        self.assertEqual(client.get("/api/briefings/index.json").json()["briefings"], [])
        self.assertNotIn(SENTENCE, client.get("/api/answers").content)
        # Shared links: the night and its research runs are no shared answer and no run.
        for name in (record["version"], *research_runs):
            same(f"/api/answers/{name}", "/api/answers/never-made")
            same(f"/api/runs/{name}", "/api/runs/never-made")
            same(f"/api/runs/{name}/citations/P1.1", "/api/runs/never-made/citations/P1.1")
        # The dashboard itself, and the mark, without the password or with a wrong one.
        for password in (None, "guess"):
            headers = {PASSWORD_HEADER: password} if password else {}
            refused = client.get("/api/dashboard", headers=headers)
            self.assertEqual(refused.status_code, 401)
            self.assertNotIn(SENTENCE, refused.content)
            same(f"/api/dashboard/briefings/{record['version']}/mark", f"/api/dashboard/briefings/{never_night}/mark",
                 method="post", json={"good": True, "reason": "Fine."}, headers=headers)
        # Search and the MCP server: a keyword search for the trial's own words finds what a search for words never
        # written finds, and reading around its claim or night answers as for a ref that names nothing.
        index = bundle.served_index(self.paths.bundle_root, self.paths.archive)
        for query in ("PRIVATE DRAFT SENTENCE", record["version"], "claim-1-1"):
            self.assertEqual(search_bm25(query, index_path=index.keywords),
                             search_bm25("zzyzx qwerty", index_path=index.keywords), query)
        read = archive_reading(index)

        def reading(ref):
            try:
                return repr(read(ref)).replace(ref, "REF")
            except Refused as error:
                return f"refused: {error}".replace(ref, "REF")

        for ref, made_up in (("claim-1-1", "claim-9-9"), (record["version"], never_night), ("pick-1", "pick-9")):
            self.assertEqual(reading(ref), reading(made_up), ref)
        # Neither holds any trace of the trial, nor does the public folder.
        for path in [*Path(self.paths.bundle_root).rglob("*"), *Path(self.paths.public).rglob("*"), self.paths.archive]:
            self.assertNotIn(SENTENCE, _bytes(path), path)
        self.assertFalse((self.paths.bundle_root / published.STORE).exists())


def _bytes(path):
    return path.read_bytes() if path.is_file() else b""


class PublishingCommandTest(unittest.TestCase):
    """`python -m scripts.deploy briefings on|off|status`: the one setting, saved and published with no deploy."""

    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root, self.public = folder / "bundles", folder / "public"
        self.root.mkdir()
        store = self.root / published.STORE
        store.mkdir()
        (store / "2026-12-14.json").write_text(json.dumps({"format": published.FORMAT, "date": "2026-12-14",
                                                           "published_at": "2026-12-14T03:40:00Z", "items": [],
                                                           "documents": {}, "version": 1, "history": []}))
        (store / "2026-12-15.json").write_text("{half a fi")
        self.private, self.test = folder / "archive" / "briefings", folder / "briefing_test.json"
        (self.private / "drafts").mkdir(parents=True)
        self.enterContext(patch.object(briefing_ready, "TEST", self.test))

    def command(self, state):
        said = io.StringIO()
        with redirect_stdout(said):
            main(["briefings", state, "--root", str(self.root), "--public", str(self.public),
                  "--private", str(self.private)])
        return said.getvalue()

    def refused(self):
        """What `briefings on` says when it is refused; the setting must not have been touched."""
        said = io.StringIO()
        with redirect_stderr(said), self.assertRaises(SystemExit) as stopped:
            self.command("on")
        self.assertEqual(stopped.exception.code, 1)
        self.assertFalse(publishing.is_on(self.root))
        return said.getvalue().splitlines()[1:]

    def trial(self, day, state="drafted", publishing="off", time="033000"):
        name = f"daily-202612{day:02}T{time}Z"
        items = [{"pick": "pick-1"}] if state == "drafted" else []
        (self.private / "drafts" / f"{name}.json").write_text(json.dumps(
            {"version": name, "day": f"2026-12-{day:02}", "state": state, "publishing": publishing, "items": items}))

    def tested(self, held=5, of=10, sources=("eia_news", "ofgem"), told=(8, 10), **changed):
        self.test.write_text(json.dumps({"format": briefing_ready.FORMAT, "coverage": {"held": held, "of": of},
                                         "scoring_rules": briefing_ready.APPROVED_RULES,
                                         "judge_instructions": briefing_ready.APPROVED_JUDGE,
                                         "judge_model": briefing_ready.APPROVED_JUDGE_MODEL,
                                         "repeat_of": [], "nights_from": None,
                                         "required_stories": self.stories(*told),
                                         "nightly_sources": list(sources), **changed}))

    def stories(self, told, of, unreadable=0, lost=0):
        return {"told": told, "of": of, "judge_unreadable": unreadable, "lost_to_provider": lost, "not_evaluable": 0}

    def ready(self):
        self.tested()
        for day in range(1, 11):
            self.trial(day)

    def test_it_is_refused_until_the_final_test_the_coverage_and_ten_trial_nights_are_there(self):
        self.assertEqual(self.refused(), [
            "- The final test on the held-out days is not recorded, so neither the test nor the nightly source coverage "
            "can be shown.",
            "- 0 of 10 trial nights have drafted a private briefing."])
        self.ready()
        self.assertIn("is on", self.command("on"))

    def test_quiet_failed_repeated_and_published_nights_are_no_trials(self):
        self.ready()
        (self.private / "drafts" / "daily-20261210T033000Z.json").unlink()
        self.trial(9, time="150000")  # a second run of a day that has one
        for day, state in ((11, "failed"), (12, "capped"), (13, "nothing_picked"), (14, "all_dropped")):
            self.trial(day, state)
        self.trial(15, publishing="on")
        (self.private / "drafts" / "daily-20261216T033000Z.json").write_text("{half a fi")
        self.assertEqual(self.refused(), ["- 9 of 10 trial nights have drafted a private briefing."])

    def test_it_is_refused_below_half_of_the_stories_or_once_a_counted_source_is_paused(self):
        self.ready()
        self.tested(held=49, of=100, sources=("eia_news", "bls"))
        self.assertEqual(self.refused(), [
            "- The nightly sources held 49 of the 100 stories of the final test (49%); at least 50% is needed.",
            "- The nightly run no longer collects bls, which the test's coverage counted."])

    def test_it_is_refused_when_the_briefing_told_less_than_the_pass_mark(self):
        self.ready()
        self.tested(told=(79, 100))
        self.assertEqual(self.refused(), [
            "- The briefing told 79 of the 100 required stories the archive held (79%); the pass mark is 80%."])
        for told, shown in (((7999, 10000), "79.99%"), ((799999, 1000000), "79.9999%"), ((1, 3), "33%")):
            with self.subTest(told):
                self.tested(told=told)
                self.assertIn(f"({shown}); the pass mark is 80%.", self.refused()[0])
        self.tested(told=(8, 15, 4, 1))
        self.assertEqual(self.refused(), [
            "- The briefing told 8 of the 15 required stories the archive held (53%; 4 whose judge's answer could not be "
            "read and 1 lost to the provider count as missed; the scorer's --from asks the judge again only for those "
            "answers and makes again only the nights that lost a story); the pass mark is 80%."])
        for exactly in ((4, 5), (12, 15), (80, 100)):
            with self.subTest(exactly):
                self.tested(told=exactly)
                self.assertEqual(briefing_ready.test_problems(self.test, ("eia_news", "ofgem")), [])

    def test_it_is_refused_when_the_test_was_scored_by_other_rules_than_the_approved_ones(self):
        self.ready()
        self.tested(scoring_rules="0123456789abcdef", judge_instructions=None, judge_model="gpt-6-sol")
        self.assertEqual(self.refused(), [
            f"- The final test was scored by the scoring rules 0123456789abcdef, not the approved "
            f"{briefing_ready.APPROVED_RULES}.",
            f"- The final test was scored by the judge's instructions None, not the approved "
            f"{briefing_ready.APPROVED_JUDGE}.",
            "- The final test was scored by the judge model gpt-6-sol, not the approved gpt-6-luna."])

    def test_a_repeat_of_the_final_test_never_counts(self):
        self.ready()
        self.tested(repeat_of=["held_out-20261230T080000Z"])
        self.assertEqual(self.refused(), ["- The recorded test repeats an earlier one (held_out-20261230T080000Z), and "
                                          "only the first counts."])

    def test_a_test_completed_from_an_earlier_pass_counts_and_it_says_so(self):
        self.ready()
        nights_from = {"results": ["held_out-1", "held_out-2"], "commits": ["c0ffee"], "nights_made_again": 1,
                       "nights_made_later": 2, "answers_asked_again": 3}
        self.tested(nights_from=nights_from)
        how = ("The test was completed with --from (held_out-1, then held_out-2), which keeps every other night and answer "
               "as it was: nights that had lost a required story to the provider, stopped the test with failed reranking or were "
               "answered by another version of the model, made again: 1; nights that had never ended, made then: 2; "
               "judge's answers that could not be read, asked for again: 3.")
        said = self.command("on")
        self.assertIn(how, said)
        self.assertIn("is on", said)
        self.command("off")
        self.tested(nights_from=nights_from, told=(79, 100))
        self.assertEqual(self.refused(), [
            f"- The briefing told 79 of the 100 required stories the archive held (79%); the pass mark is 80%. {how}"])

    def test_a_record_that_cannot_be_read_is_no_record(self):
        self.ready()
        for text in ("{half a fi", "[]", "{}"):
            with self.subTest(text):
                self.test.write_text(text)
                self.assertIn("cannot be read", self.refused()[0])
        for changed in ({"format": "other"}, {"repeat_of": None}, {"nights_from": {"results": ["held_out-1"]}}, {"coverage": {"held": 0, "of": 0}}, {"coverage": {"held": 3, "of": 2}},
                        {"coverage": {"held": True, "of": 1}}, {"coverage": {"held": None, "of": 1}},
                        {"required_stories": None}, {"required_stories": {"told": 8, "of": 10}},
                        {"required_stories": self.stories(0, 0)}, {"required_stories": self.stories(3, 2)},
                        {"required_stories": self.stories(9, 10, 1, 1)}, {"required_stories": self.stories(9, 10, -1)}):
            with self.subTest(changed=changed):
                self.tested(**changed)
                self.assertIn("cannot be read", self.refused()[0])

    def test_turning_it_off_needs_nothing_and_turning_it_on_needs_the_private_store(self):
        self.assertIn("is off", self.command("off"))
        self.ready()
        with redirect_stderr(io.StringIO()) as said, self.assertRaises(SystemExit):
            main(["briefings", "on", "--root", str(self.root), "--public", str(self.public)])
        self.assertIn("--private", said.getvalue())
        self.assertFalse(publishing.is_on(self.root))

    def listed(self):
        return [entry["date"] for entry in json.loads((self.public / "briefings" / "index.json").read_text())["briefings"]]

    def test_off_until_turned_on_and_either_way_a_published_briefing_stays(self):
        said = self.command("status")
        self.assertIn("is off", said)
        self.assertIn("Left out of the public copy: 2026-12-15.json, because it cannot be read as a JSON object.", said)
        self.assertFalse((self.root / publishing.SETTING).exists())
        self.ready()
        self.assertIn("is on", self.command("on"))
        self.assertEqual(json.loads((self.root / publishing.SETTING).read_text()), {"on": True})
        self.assertEqual(self.listed(), ["2026-12-14"])
        self.assertIn("stay as they are", self.command("off"))
        self.assertFalse(publishing.is_on(self.root))
        self.assertEqual(self.listed(), ["2026-12-14"])
        self.assertFalse((self.root / f".{publishing.SETTING}").exists())  # no half-written setting left behind


class TrialNightsTest(Nights):
    """The switch for the paid models (`site.sh briefing-trials-on`): the day it was turned on, or nothing."""

    def setUp(self):
        super().setUp()
        self.store = self.paths.archive.parent / "briefings"
        self.enterContext(patch("scripts.briefing.models.make_models", fake_models))  # the real ones' place

    def drafted(self, *days, publishing="off"):
        (self.store / "drafts").mkdir(parents=True, exist_ok=True)
        for day in days:
            name = f"daily-202612{day:02}T033000Z"
            (self.store / "drafts" / f"{name}.json").write_text(json.dumps(
                {"version": name, "day": f"2026-12-{day:02}", "state": "drafted", "publishing": publishing,
                 "items": [{"pick": "pick-1"}]}))

    def spent(self, day, dollars):
        (self.store / "spend").mkdir(parents=True, exist_ok=True)
        (self.store / "spend" / f"2026-12-{day:02}.json").write_text(json.dumps(
            {"steps": [{"stage": "research", "for": "pick-1", "key": "k", "most": 0.1, "cost": dollars}]}))

    def briefing(self, day, since=1):
        """One night with a new story and the trials switched on `since`: the briefing step's detail."""
        self.night(day - 1)
        self.collectors.articles = [article(date(2026, 12, day - 1), "1", "Henry Hub prices rose.")]
        self.record = self.night(day, briefing_since=since and date(2026, 12, since))
        self.assertEqual(self.record["status"], "succeeded", self.record["steps"])
        return test_daily_run.step(self.record, "briefing")["detail"]

    def test_only_a_day_switches_the_trials_on(self):
        for setting in (None, "", "off", "on", "yes", "2026-13-01"):
            self.assertIsNone(trials.since(setting), setting)
        self.assertEqual(trials.since(" 2026-12-27\n"), date(2026, 12, 27))

    def test_switched_off_no_model_is_called(self):
        detail = self.briefing(14, since=None)
        self.assertIn("no briefing models are switched on", detail["next"])
        self.assertFalse((self.store / "drafts").exists())

    def test_switched_on_a_night_drafts_with_the_real_models_and_keeps_the_draft_private(self):
        detail = self.briefing(14, since=14)
        self.assertEqual((detail["publishing"], detail["briefing"]["state"]), ("off", "drafted"))
        self.assertEqual(detail["published"], {"published": None, "reason": "publishing is off"})
        self.assertEqual(trials.drafted_days(self.store), ["2026-12-14"])
        for root in (self.paths.bundle_root, self.paths.public):
            for path in Path(root).rglob("*"):
                self.assertFalse(path.is_file() and SENTENCE in path.read_bytes(), path)
        status = json.loads((self.paths.public / "status.json").read_text())
        self.assertEqual(status["sections"]["briefing"]["state"], "held")  # no visitor is told of it

    def test_the_trial_ends_by_itself_after_ten_nights_with_a_draft(self):
        self.drafted(*range(2, 12))
        detail = self.briefing(14)
        self.assertIn("10 of its nights", detail["next"])
        self.assertNotIn("briefing", detail)
        self.assertFalse((self.store / "spend").exists())

    def test_the_night_that_completes_the_trial_says_so_in_its_email_once(self):
        self.drafted(*range(2, 10))
        self.assertNotIn("notice", self.briefing(14))
        self.collectors.articles = [article(date(2026, 12, 14), "2", "Brent prices fell.")]
        last = self.night(15, briefing_since=date(2026, 12, 1))
        self.assertEqual(test_daily_run.step(last, "briefing")["detail"]["briefing"]["state"], "drafted")
        subject, body = report.alert(last)
        self.assertIn("succeeded with a notice", subject)
        self.assertIn("the trial is over, since 10 of its nights drafted a briefing. Read and mark them", body)
        self.collectors.articles = [article(date(2026, 12, 15), "3", "Coal prices fell.")]
        after = self.night(16, briefing_since=date(2026, 12, 1))
        self.assertIn("held: the trial is over", test_daily_run.step(after, "briefing")["detail"]["next"])
        self.assertIsNone(report.alert(after))

    def test_the_trial_ends_by_itself_when_another_night_could_pass_its_dollar(self):
        for day in range(2, 11):
            self.spent(day, 0.0999)  # nights that failed after paying draft nothing and are paid for all the same
        self.assertIsNone(trials.over(self.store, date(2026, 12, 1), date(2026, 12, 13)))
        self.spent(11, 0.002)
        detail = self.briefing(14)
        self.assertIn("$0.90 of its $1.00", detail["next"])
        self.assertNotIn("briefing", detail)

    def test_a_trial_counts_from_the_day_it_was_switched_on(self):
        self.drafted(*range(2, 12))
        for day in range(2, 12):
            self.spent(day, 0.1)
        self.assertIsNotNone(trials.over(self.store, date(2026, 12, 2), date(2026, 12, 14)))
        self.assertIsNone(trials.over(self.store, date(2026, 12, 12), date(2026, 12, 14)))  # switched on again
        # A day still to come would count nothing until then, so it does not switch them on.
        self.assertIn("2026-12-15", trials.over(self.store, date(2026, 12, 15), date(2026, 12, 14)))

    def test_a_night_run_again_belongs_to_the_night_it_was(self):
        self.drafted(*range(2, 12))
        self.spent(11, 0.1)
        self.assertIsNone(trials.over(self.store, date(2026, 12, 1), date(2026, 12, 11)))

    def test_a_spend_record_that_cannot_be_read_counts_as_a_whole_night(self):
        for day in range(2, 12):
            self.spent(day, 0.0)
        self.assertIsNone(trials.over(self.store, date(2026, 12, 1), date(2026, 12, 14)))
        for day in range(2, 12):
            (self.store / "spend" / f"2026-12-{day:02}.json").write_text("{half a fi")
        self.assertIn("$1.00 of its $1.00", trials.over(self.store, date(2026, 12, 1), date(2026, 12, 14)))

    def test_a_spend_record_with_an_amount_that_is_no_sum_of_money_counts_as_a_whole_night(self):
        for amounts in ('"most": NaN, "cost": null', '"most": 0.01, "cost": NaN', '"most": 0.01, "cost": -5',
                        '"most": 0.01, "cost": -Infinity', '"most": 0.01, "cost": "0"', '"most": true, "cost": null',
                        '"most": 0.01, "cost": null, "metered": {"gpt-6-luna": NaN}'):
            with self.subTest(amounts):
                self.spent(2, 0.0)
                (self.store / "spend" / "2026-12-02.json").write_text(
                    f'{{"steps": [{{"stage": "picking", "key": "k", {amounts}}}]}}')
                spend = money.NightSpend(self.store, "2026-12-02")
                self.assertEqual(spend.spent(), money.CAP)
                self.assertIn("cannot be read", spend.why_not("picking", 0.001))
        for day in range(3, 12):
            self.spent(day, 0.1)
        self.assertIn("$1.00 of its $1.00", trials.over(self.store, date(2026, 12, 1), date(2026, 12, 14)))

    def test_a_spend_record_with_a_step_that_names_no_stage_counts_as_a_whole_night(self):
        self.spent(2, 0.0)
        (self.store / "spend" / "2026-12-02.json").write_text('{"steps": [{"key": "k", "most": 0.01, "cost": 0.01}]}')
        spend = money.NightSpend(self.store, "2026-12-02")
        self.assertEqual(spend.spent(), money.CAP)
        self.assertIn("cannot be read", spend.why_not("picking", 0.001))

    def test_once_publishing_is_on_the_nights_go_on_after_the_trial(self):
        self.drafted(*range(2, 12))
        self.night(12)
        publishing.switch(self.paths.bundle_root, on=True)
        self.assertEqual(self.briefing(14)["published"]["published"], "2026-12-14")


class TrialsOfTheStoreTest(unittest.TestCase):
    """What the dashboard reads when the store holds odd files: they are left out, never shown half."""

    def test_a_draft_that_cannot_be_read_is_shown_as_unreadable_and_other_files_are_left_out(self):
        store = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (store / "drafts").mkdir()
        (store / "drafts" / "daily-20261214T033000Z.json").write_text("{not json")
        (store / "drafts" / "notes.json").write_text("{}")
        (store / "drafts" / "daily-20261215T033000Z.json").write_text(json.dumps(
            {"version": "daily-20261215T033000Z", "day": "2026-12-15", "state": "nothing_picked", "items": []}))
        (store / "drafts" / "daily-20261216T033000Z.json").write_text(json.dumps(
            {"version": "daily-20261216T033000Z", "day": "2026-12-16", "state": "drafted", "items": [{"pick": "p"}],
             "picking": {"rejected": [{"id": "pick-2"}]}}))  # an older or hand-edited draft, missing its keys
        with self.assertLogs("scripts.briefing.trials", "WARNING"):
            shown = trials.trials(store, root=None, archive=store / "archive.sqlite3")
        self.assertEqual([(each["night"], each["state"]) for each in shown], [
            ("daily-20261216T033000Z", "unreadable"), ("daily-20261215T033000Z", "nothing_picked"),
            ("daily-20261214T033000Z", "unreadable")])
        self.assertEqual((shown[1]["briefing"], shown[1]["considered"]["documents"]), (None, []))
        self.assertEqual(shown[2]["day"], "2026-12-14")

    def test_everything_set_aside_after_the_list_is_named_with_its_stage_and_reason(self):
        draft = {"picking": {"rejected": [{"id": "pick-4", "reason": "names nothing new tonight"}],
                             "merged": [{"id": "pick-2", "into": "pick-1", "reason": "shares doc-1 with pick-1"}],
                             "skipped_for_money": [{"pick": "pick-3", "question": "Q", "reason": "over the cap"}]},
                 "research": [{"pick": "pick-1", "counts": True},
                              {"pick": "pick-5", "counts": False, "reason": "no cited answer (refused)"},
                              {"pick": "pick-6", "counts": False, "error": "RuntimeError: down"}],
                 "writing": {"rejected": [{"item": 2, "pick": "pick-1", "reason": "names no claim"}]},
                 "checking": {"dropped": [{"pick": "pick-1", "reason": "the quote does not say it",
                                           "sentences": ["Prices fell."]}]}}
        self.assertEqual([(each["stage"], each["what"], each["reason"]) for each in trials.dropped(draft)], [
            ("picking", "pick-4", "names nothing new tonight"), ("picking", "pick-2", "shares doc-1 with pick-1"),
            ("research", "pick-3", "over the cap"), ("research", "pick-5", "no cited answer (refused)"),
            ("research", "pick-6", "RuntimeError: down"), ("writing", "pick-1", "names no claim"),
            ("checking", "pick-1", "the quote does not say it")])
        self.assertEqual(trials.dropped(draft)[-1]["sentences"], ["Prices fell."])


if __name__ == "__main__":
    unittest.main()
