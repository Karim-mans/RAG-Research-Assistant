from contextlib import closing, redirect_stdout
from datetime import datetime, timezone
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.ingestion import storage
from scripts.ingestion.evidence import prepare_files
from scripts.ingestion.storage import (MIGRATIONS, SCHEMA_VERSION, SOURCE_ASSETS_SQL, _add_document_summaries,
                                       _add_forecast_tables, _add_forecaster_figures, _add_observation_versions,
                                       _add_pdf_table_pages, _add_refresh_state, _add_yearly_forecasts, _migrate_assets, _upgrade_snapshots,
                                       prepare_database, revert_forecaster_figures,
                                       revert_observation_versions, revert_yearly_forecasts,
                                       schema_version)

FIGURE = f"INSERT INTO forecaster_figures VALUES ({', '.join('?' * 14)})"
FIGURE_ROW = ("world_bank", "WB_BRENT", "2026-10", "October 2026", "2027", 1, 79.0, None, "2026-10-28", "2026-10-28",
              "https://example.org", "aa", "Forecast!L27", "2026-10-28T03:40:00+00:00")


class AssetMigrationTests(unittest.TestCase):
    def setUp(self):
        self.data = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.db = self.enterContext(closing(sqlite3.connect(self.data / "archive.sqlite3")))
        self.db.executescript("""
            PRAGMA user_version=1;
            CREATE TABLE steo_assets(edition, released_on, kind, sha256, url, local_path, retrieved_at);
            CREATE TABLE ons_series_snapshots(cdid, url, retrieved_at, sha256, raw_json);
        """)
        self.steo = ("2025-01", "2025-01-14", "report", "digest", "https://eia/report", "data/eia_steo/report.pdf", "first")
        with self.db:
            self.db.execute("INSERT INTO steo_assets VALUES (?,?,?,?,?,?,?)", self.steo)

    def manifest(self, raw=b'{"values": [1]}'):
        path = self.data / "research_sources/bls/series.json"
        path.parent.mkdir(parents=True)
        path.write_bytes(raw)
        entry = dict(url="https://bls/series", path="data/research_sources/bls/series.json", kind="index_series",
                     retrieved_at="second", sha256=sha256(raw).hexdigest(), series_id="CU", bytes=len(raw),
                     archive_label="BLS series", published_on="2025-01-14", publisher_url="https://bls/")
        (self.data / "research_sources/assets.json").write_text(json.dumps([entry]))
        return path, entry

    def test_migrates_all_sources_and_is_idempotent(self):
        _, entry = self.manifest()
        raw = b'{"description": {"cdid": "D7G7"}}'
        digest = sha256(raw).hexdigest()
        with self.db:
            self.db.execute(SOURCE_ASSETS_SQL)
            self.db.execute("INSERT INTO source_assets VALUES (?,?,?,?,?,?,?)",
                            ("bls", entry["kind"], entry["url"], entry["sha256"], entry["path"], entry["retrieved_at"],
                             '{"parsed_file":"cached"}'))
            self.db.execute("INSERT INTO ons_series_snapshots VALUES (?,?,?,?,?)",
                            ("D7G7", "https://ons/series", "third", digest, raw))
        self.assertEqual(prepare_database(self.db), 0)
        self.assertEqual(self.db.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
        rows = {source: (kind, url, sha, path, stamp, json.loads(meta))
                for source, kind, url, sha, path, stamp, meta in self.db.execute("SELECT * FROM source_assets")}
        self.assertEqual(rows["eia_steo"], ("report", "https://eia/report", "digest", "data/eia_steo/report.pdf",
                                           "first", {"edition": "2025-01", "released_on": "2025-01-14"}))
        self.assertEqual(rows["bls"], ("index_series", entry["url"], entry["sha256"], entry["path"], "second",
                                      {k: entry[k] for k in ("archive_label", "bytes", "published_on", "publisher_url", "series_id")} | {"parsed_file": "cached"}))
        path = self.data / "research_sources/ons" / digest[:16] / "D7G7.json"
        self.assertEqual(rows["ons"], ("index_series", "https://ons/series", digest, str(path), "third",
                                      {"title": "D7G7", "series_id": "D7G7"}))
        self.assertEqual(path.read_bytes(), raw)
        self.assertEqual(len(rows), 3)
        stamp, changes = path.stat().st_mtime_ns, self.db.total_changes
        self.assertEqual(prepare_database(self.db), 0)
        self.assertEqual((path.stat().st_mtime_ns, self.db.total_changes), (stamp, changes))

    def test_bad_manifest_rolls_back_registry_and_version(self):
        path, _ = self.manifest()
        path.write_bytes(b"changed")
        self.db.execute(SOURCE_ASSETS_SQL)
        with self.assertRaisesRegex(ValueError, "checksum mismatch"):
            prepare_database(self.db)
        self.assertEqual(self.db.execute("PRAGMA user_version").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM source_assets").fetchone()[0], 0)

    def test_fills_missing_edition_metadata_and_rejects_conflicts(self):
        self.db.execute(SOURCE_ASSETS_SQL)
        with self.db:
            self.db.execute("INSERT INTO source_assets VALUES (?,?,?,?,?,?,?)",
                            ("eia_steo", "report", "https://eia/report", "digest", "path", "first",
                             '{"parsed_file": "cached", "released_on": "wrong"}'))
        with self.assertRaisesRegex(ValueError, "Conflicting STEO"):
            prepare_database(self.db)
        self.assertEqual(self.db.execute("PRAGMA user_version").fetchone()[0], 1)
        with self.db:
            self.db.execute("""UPDATE source_assets SET metadata_json = '{"parsed_file":"cached"}'""")
        prepare_database(self.db)
        self.assertEqual(json.loads(self.db.execute("SELECT metadata_json FROM source_assets").fetchone()[0]),
                         {"parsed_file": "cached", "edition": "2025-01", "released_on": "2025-01-14"})

    def test_fresh_database_and_in_memory_ons(self):
        with closing(sqlite3.connect(":memory:")) as db:
            self.assertEqual(prepare_database(db), 0)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)
            self.assertEqual(db.execute("SELECT count(*) FROM source_assets").fetchone()[0], 0)
        with closing(sqlite3.connect(":memory:")) as db:
            db.executescript("""CREATE TABLE ons_series_snapshots(cdid,url,retrieved_at,sha256,raw_json);
                                INSERT INTO ons_series_snapshots VALUES ('A','url','stamp','digest',X'7B7D');""")
            with self.assertRaisesRegex(ValueError, "file-backed database"):
                prepare_database(db)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT name FROM sqlite_master").fetchall(), [("ons_series_snapshots",)])

    def test_prepare_files_requires_the_migration(self):
        with self.assertRaisesRegex(ValueError, "uv run python -m scripts.ingestion --migrate-metadata"):
            prepare_files(self.db, self.data)


class SchemaTests(unittest.TestCase):
    def objects(self, db):
        return db.execute("SELECT type, name FROM sqlite_master WHERE sql IS NOT NULL ORDER BY 1, 2").fetchall()

    def test_fresh_archive_gets_the_complete_schema(self):
        with closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)
            self.assertEqual(self.objects(db), [
                ("index", "snapshots_by_document"), ("index", "snapshots_by_url"), ("table", "document_summaries"),
                ("table", "forecast_values"), ("table", "forecaster_figures"), ("table", "latest_observations"),
                ("table", "observation_versions"), ("table", "pdf_table_pages"), ("table", "snapshots"),
                ("table", "source_assets"), ("table", "source_refresh_state"),
                ("table", "yearly_forecasts"), ("view", "document_metadata")])

    def test_version_five_archive_gains_only_the_forecast_tables(self):
        # The live archive is at version 5: the forecast tables arrive empty and nothing already saved changes.
        with closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)
            with db:
                db.execute("DROP TABLE forecast_values")
                db.execute("DROP TABLE latest_observations")
                db.execute("DROP TABLE observation_versions")
                db.execute("DROP TABLE yearly_forecasts")
                db.execute("DROP TABLE forecaster_figures")
                db.execute("PRAGMA user_version = 5")
                db.execute("INSERT INTO snapshots VALUES (1,'url','stamp','hash','{}',x'00')")
                db.execute("INSERT INTO source_assets VALUES ('bls','pdf','url','digest','path','stamp','{}')")
                db.execute("INSERT INTO document_summaries VALUES (1,'hash','model','About gas.','stamp')")
            before = self.objects(db)
            rows = [db.execute(f"SELECT * FROM {table}").fetchall()
                    for table in ("snapshots", "source_assets", "document_summaries")]
            self.assertEqual(prepare_database(db), 0)
            self.assertEqual(self.objects(db), sorted(before + [("table", "forecast_values"),
                                                                ("table", "latest_observations"),
                                                                ("table", "observation_versions"),
                                                                ("table", "yearly_forecasts"),
                                                                ("table", "forecaster_figures")]))
            self.assertEqual([db.execute(f"SELECT * FROM {table}").fetchall()
                              for table in ("snapshots", "source_assets", "document_summaries")], rows)
            self.assertEqual(db.execute("SELECT count(*) FROM forecast_values").fetchone()[0], 0)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)

    def test_version_six_archive_keeps_its_rows_and_its_values_become_first_versions(self):
        with closing(sqlite3.connect(":memory:")) as db:
            self.version_six(db)
            before, rows = self.objects(db), self.rows(db)
            started = datetime.now(timezone.utc).isoformat()
            self.assertEqual(prepare_database(db), 0)
            self.assertEqual(self.objects(db), sorted(before + [("table", "observation_versions"),
                                                                ("table", "yearly_forecasts"),
                                                                ("table", "forecaster_figures")]))
            self.assertEqual(self.rows(db), rows)
            versions = db.execute("SELECT series_id, observed_on, frequency, value, request, first_seen "
                                  "FROM observation_versions ORDER BY observed_on").fetchall()
            self.assertEqual([v[:5] for v in versions], rows["latest_observations"])
            # When they were really collected was never recorded, so they count from the upgrade.
            self.assertTrue(all(started <= v[5] <= datetime.now(timezone.utc).isoformat() for v in versions), versions)

    def test_the_way_back_leaves_a_version_six_archive_that_can_be_upgraded_again(self):
        with closing(sqlite3.connect(":memory:")) as db:
            self.version_six(db)
            before, rows = self.objects(db), self.rows(db)
            prepare_database(db)
            self.take_back_figures(db)  # the newest version first
            self.take_back(db)
            revert_observation_versions(db)
            self.assertEqual((self.objects(db), self.rows(db)), (before, rows))
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 6)
            with self.assertRaisesRegex(ValueError, "version 6, not 7"):
                revert_observation_versions(db)
            prepare_database(db)
            self.assertEqual(db.execute("SELECT count(*) FROM observation_versions").fetchone()[0], 2)

    def test_taking_observation_versions_back_refuses_a_version_eight_archive_and_changes_nothing(self):
        with closing(sqlite3.connect(":memory:")) as db:
            self.version_six(db)
            self.prepare_version_eight(db)
            self.collect_yearly_forecasts(db)
            before = self.contents(db)
            with self.assertRaisesRegex(ValueError, "version 8, not 7"):
                revert_observation_versions(db)
            self.assertEqual(self.contents(db), before)

    def test_version_seven_archive_gains_only_yearly_forecasts(self):
        # Archives reached version 7 with observation_versions. The steps and numbers are written out, not read from
        # MIGRATIONS: with the two newest in the other order, such an archive never gets the table, and nothing fails.
        to_seven = (_upgrade_snapshots, _migrate_assets, _add_refresh_state, _add_pdf_table_pages,
                    _add_document_summaries, _add_forecast_tables, _add_observation_versions)
        with closing(sqlite3.connect(":memory:")) as db:
            with patch.object(storage, "MIGRATIONS", to_seven), patch.object(storage, "SCHEMA_VERSION", 7):
                prepare_database(db)
            with db:
                db.execute("INSERT INTO snapshots VALUES (1,'url','stamp','hash','{}',x'00')")
                db.execute("INSERT INTO forecast_values VALUES "
                           "('NGHHUUS','2026-11','2026-12',3.4,'forecast',1,'nov26_base.xlsx','2tab','D40')")
                db.execute("INSERT INTO latest_observations VALUES ('NGHHUUS','2026-12-10','daily',4.2,'request')")
                db.executemany("INSERT INTO observation_versions VALUES ('NGHHUUS','2026-12-10','daily',?,'request',?)",
                               [(4.12, "2026-12-11T04:00:00+00:00"), (4.2, "2026-12-15T04:00:00+00:00")])
            versions = "SELECT * FROM observation_versions ORDER BY first_seen"
            before, rows, kept = self.objects(db), self.rows(db), db.execute(versions).fetchall()
            self.assertEqual(schema_version(db), 7)
            self.prepare_version_eight(db)
            self.assertEqual(schema_version(db), 8)
            self.assertEqual(self.objects(db), sorted(before + [("table", "yearly_forecasts")]))
            self.assertEqual((self.rows(db), db.execute(versions).fetchall()), (rows, kept))
            self.assertEqual(db.execute("SELECT count(*) FROM yearly_forecasts").fetchone()[0], 0)

    def version_six(self, db):
        """An archive as it was before versions of a figure were kept, with a row in every kind of table."""
        prepare_database(db)
        with db:
            db.execute("DROP TABLE forecaster_figures")
            db.execute("DROP TABLE yearly_forecasts")
            db.execute("DROP TABLE observation_versions")
            db.execute("PRAGMA user_version = 6")
            db.execute("INSERT INTO snapshots VALUES (1,'url','stamp','hash','{}',x'00')")
            db.execute("INSERT INTO source_assets VALUES ('bls','pdf','url','digest','path','stamp','{}')")
            db.execute("INSERT INTO forecast_values VALUES "
                       "('NGHHUUS','2026-11','2026-12',3.4,'forecast',7,'nov26_base.xlsx','2tab','D40')")
            db.executemany("INSERT INTO latest_observations VALUES ('NGHHUUS',?,'daily',?,'request')",
                           [("2026-12-10", 4.12), ("2026-12-11", 4.05)])

    def rows(self, db):
        return {table: db.execute(f"SELECT * FROM {table}").fetchall()
                for table in ("snapshots", "source_assets", "forecast_values", "latest_observations")}

    def test_the_archive_before_yearly_forecasts_gains_only_their_table(self):
        with closing(sqlite3.connect(":memory:")) as db:
            self.prepare_version_eight(db)
            with db:
                db.execute("DROP TABLE yearly_forecasts")
                db.execute(f"PRAGMA user_version = {MIGRATIONS.index(_add_yearly_forecasts)}")
                db.execute("INSERT INTO snapshots VALUES (1,'url','stamp','hash','{}',x'00')")
                db.execute("INSERT INTO forecast_values VALUES "
                           "('NGHHUUS','2026-11','2026-12',3.4,'forecast',1,'nov26_base.xlsx','2tab','D40')")
            before = self.objects(db)
            rows = [db.execute(f"SELECT * FROM {table}").fetchall() for table in ("snapshots", "forecast_values")]
            self.prepare_version_eight(db)
            self.assertEqual(self.objects(db), sorted(before + [("table", "yearly_forecasts")]))
            self.assertEqual([db.execute(f"SELECT * FROM {table}").fetchall()
                              for table in ("snapshots", "forecast_values")], rows)
            self.assertEqual(db.execute("SELECT count(*) FROM yearly_forecasts").fetchone()[0], 0)

    def test_the_way_back_from_yearly_forecasts_leaves_the_rest_and_can_be_upgraded_again(self):
        with closing(sqlite3.connect(":memory:")) as db:
            before = self.before_yearly_forecasts(db)
            self.prepare_version_eight(db)
            upgraded = self.contents(db)
            self.collect_yearly_forecasts(db)
            self.assertIn("2 collected forecasts", self.take_back(db))
            self.assertEqual(self.contents(db), before)
            self.prepare_version_eight(db)
            self.assertEqual(self.contents(db), upgraded)

    def test_the_way_back_refuses_any_other_version_and_changes_nothing(self):
        after = MIGRATIONS.index(_add_yearly_forecasts) + 1
        for version in (0, after - 1, after + 1):
            with self.subTest(version=version), closing(sqlite3.connect(":memory:")) as db:
                self.prepare_version_eight(db)
                self.collect_yearly_forecasts(db)
                db.execute(f"PRAGMA user_version = {version}")
                before = self.contents(db)
                with self.assertRaisesRegex(ValueError, f"version {version}, not {after}"):
                    self.take_back(db)
                self.assertEqual(self.contents(db), before)

    def test_a_way_back_that_fails_halfway_leaves_the_archive_as_it_was(self):
        def refuse_a_new_version(action, name, value, *_):
            setting = action == sqlite3.SQLITE_PRAGMA and name == "user_version" and value is not None
            return sqlite3.SQLITE_DENY if setting else sqlite3.SQLITE_OK

        with closing(sqlite3.connect(":memory:")) as db:
            self.prepare_version_eight(db)
            self.collect_yearly_forecasts(db)
            before = self.contents(db)
            db.set_authorizer(refuse_a_new_version)  # the table is gone by the time the version is set
            with self.assertRaisesRegex(sqlite3.DatabaseError, "not authorized"):
                self.take_back(db)
            db.set_authorizer(None)
            self.assertEqual(self.contents(db), before)

    def test_the_way_back_follows_its_migration_to_a_later_version(self):
        moved = (*MIGRATIONS[:MIGRATIONS.index(_add_yearly_forecasts)], lambda db: 0, _add_yearly_forecasts)
        with (patch.object(storage, "MIGRATIONS", moved), patch.object(storage, "SCHEMA_VERSION", len(moved)),
              closing(sqlite3.connect(":memory:")) as db):
            prepare_database(db)
            self.take_back(db)
            self.assertEqual(schema_version(db), len(moved) - 1)

    def test_version_eight_archive_gains_only_forecaster_figures_and_can_go_back(self):
        # Written out, not read from MIGRATIONS, for the reason given above for version 7.
        to_eight = (_upgrade_snapshots, _migrate_assets, _add_refresh_state, _add_pdf_table_pages, _add_document_summaries,
                    _add_forecast_tables, _add_observation_versions, _add_yearly_forecasts)
        self.assertEqual(MIGRATIONS[:9], (*to_eight, _add_forecaster_figures))
        with closing(sqlite3.connect(":memory:")) as db:
            self.before_yearly_forecasts(db)
            self.prepare_version_eight(db)
            self.collect_yearly_forecasts(db)
            objects, before = self.objects(db), self.contents(db)
            prepare_database(db)
            self.assertEqual((schema_version(db), self.objects(db)), (9, sorted([*objects, ("table", "forecaster_figures")])))
            self.assertEqual(db.execute("SELECT count(*) FROM forecaster_figures").fetchone()[0], 0)
            with self.assertRaisesRegex(ValueError, "version 9, not 8"):
                self.take_back(db)
            with db:
                db.execute(FIGURE, FIGURE_ROW)
            self.assertIn("with 1 collected figures", self.take_back_figures(db))
            self.assertEqual(self.contents(db), before)
            with self.assertRaisesRegex(ValueError, "version 8, not 9"):
                self.take_back_figures(db)
            self.assertEqual(self.contents(db), before)

    def test_forecaster_figures_refuse_a_malformed_row(self):
        with closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)
            db.execute(FIGURE, FIGURE_ROW)
            for column, wrong in ((2, "October 2026"), (4, "2027-Q4"), (5, 0), (6, "n/a"), (7, 41.5), (8, "October 2026"),
                                  (9, "2026-10")):
                row = [*FIGURE_ROW]
                row[5] = 2  # a second copy, so only the fault refuses it
                row[column] = wrong
                with self.subTest(wrong=wrong), self.assertRaisesRegex(sqlite3.IntegrityError, "CHECK"):
                    db.execute(FIGURE, row)

    def prepare_version_eight(self, db):
        """What the code from before forecaster figures did."""
        with patch.object(storage, "MIGRATIONS", MIGRATIONS[:8]), patch.object(storage, "SCHEMA_VERSION", 8):
            prepare_database(db)

    def take_back_figures(self, db):
        with redirect_stdout(StringIO()) as output:
            revert_forecaster_figures(db)
        return output.getvalue()

    def before_yearly_forecasts(self, db):
        """An archive as it was before yearly forecasts, with a row in every table. Returns its contents."""
        self.prepare_version_eight(db)
        with db:
            db.execute("DROP TABLE yearly_forecasts")
            db.execute(f"PRAGMA user_version = {MIGRATIONS.index(_add_yearly_forecasts)}")
            db.execute("INSERT INTO snapshots VALUES (1,'url','stamp','hash','{}',x'00')")
            db.execute("INSERT INTO source_assets VALUES ('bls','pdf','url','digest','path','stamp','{}')")
            db.execute("INSERT INTO document_summaries VALUES (1,'hash','model','About gas.','stamp')")
            db.execute("INSERT INTO forecast_values VALUES "
                       "('NGHHUUS','2026-11','2026-12',3.4,'forecast',1,'nov26_base.xlsx','2tab','D40')")
            db.execute("INSERT INTO latest_observations VALUES ('NGHHUUS','2026-12-10','daily',4.12,'request')")
            db.execute("INSERT INTO observation_versions VALUES "
                       "('NGHHUUS','2026-12-10','daily',4.12,'request','2026-12-11T04:00:00+00:00')")
        return self.contents(db)

    def collect_yearly_forecasts(self, db):
        with db:
            db.executemany("INSERT INTO yearly_forecasts VALUES ('hmt_forecasts','CPI','2026-11','2026-Q4',?,?,"
                           "'https://example.org','aa','row 2','now')", [("average", 3.7), ("highest", 4.1)])

    def contents(self, db):
        """The version with the SQL of every table, index, view and row."""
        return schema_version(db), list(db.iterdump())

    def take_back(self, db):
        with redirect_stdout(StringIO()) as output:
            revert_yearly_forecasts(db)
        return output.getvalue()

    def test_yearly_forecasts_take_years_and_fourth_quarters_and_no_figure_but_a_summary_one(self):
        insert = ("INSERT INTO yearly_forecasts (source_id, series_id, edition, target_period, statistic, value, url, "
                  "sha256, locator, retrieved_at) VALUES ('source','CPI',?,?,?,?,'https://example.org','aa','row 2','now')")
        with closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)
            db.execute(insert, ("2026-11", "2026-Q4", "average", 3.7))
            db.execute(insert, ("2026-11", "2026", "median", 3.0))
            for args in [("2026-11", "2026-Q4", "average", 3.8), ("2026-11", "2026-Q3", "average", 3.7),
                         ("2026-11", "2026-12", "average", 3.7), ("Nov 2026", "2027-Q4", "average", 3.7),
                         ("2026-11", "2027-Q4", "Example Bank", 3.7), ("2026-11", "2027-Q4", "average", None),
                         ("2026-11", "2027-Q4", "average", "n/a")]:
                with self.subTest(args=args), self.assertRaises(sqlite3.IntegrityError):
                    db.execute(insert, args)
            self.assertEqual(db.execute("SELECT count(*) FROM yearly_forecasts").fetchone()[0], 2)

    def test_version_four_archive_gains_only_the_summaries_table(self):
        # The live archive is at version 4, so this is the upgrade the maintainer applies before summarizing.
        with closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)
            with db:
                db.execute("DROP TABLE document_summaries")
                db.execute("PRAGMA user_version = 4")
                db.execute("INSERT INTO source_assets VALUES ('bls','pdf','url','digest','path','stamp','{}')")
            before = self.objects(db)
            self.assertEqual(prepare_database(db), 0)
            self.assertEqual(self.objects(db), sorted(before + [("table", "document_summaries")]))
            self.assertEqual(db.execute("SELECT count(*) FROM source_assets").fetchone()[0], 1)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)

    def test_version_two_archive_gains_only_refresh_checkpoints_and_table_rows(self):
        # An older archive still upgrades through every later migration.
        with closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)
            with db:
                db.execute("DROP TABLE source_refresh_state")
                db.execute("DROP TABLE pdf_table_pages")
                db.execute("DROP TABLE document_summaries")
                db.execute("PRAGMA user_version = 2")
                db.execute("INSERT INTO source_assets VALUES ('bls','pdf','url','digest','path','stamp','{}')")
            before = self.objects(db)
            self.assertEqual(prepare_database(db), 0)
            self.assertEqual(self.objects(db), sorted(before + [("table", "document_summaries"),
                                                                ("table", "pdf_table_pages"),
                                                                ("table", "source_refresh_state")]))
            self.assertEqual(db.execute("SELECT count(*) FROM source_assets").fetchone()[0], 1)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], SCHEMA_VERSION)

    def test_forecast_tables_refuse_missing_values_unknown_kinds_bad_dates_and_duplicates(self):
        value = "INSERT INTO forecast_values VALUES ('NGHHUUS',?,?,?,?,7,'nov26_base.xlsx','2tab','D40')"
        observation = "INSERT INTO latest_observations VALUES ('RNGWHHD',?,?,?,'request')"
        with closing(sqlite3.connect(":memory:")) as db:
            prepare_database(db)
            db.execute(value, ("2026-11", "2026-12", 3.4, "forecast"))
            db.execute(observation, ("2026-12-15", "daily", 3.9))
            for sql, args in [(value, ("2026-11", "2026-12", None, "history")),
                              (value, ("2026-11", "2026-12", "n/a", "history")),
                              (value, ("2026-11", "2026-12", 3.4, "actual")),
                              (value, ("2026-11", "2026-12", 3.5, "history")),
                              (value, ("2026-11", "Dec 2026", 3.4, "forecast")),
                              (value, ("2026-1", "2027-01", 3.4, "forecast")),
                              (observation, ("2026-12-15", "monthly", 3.9)),
                              (observation, ("2026-12-16", "daily", None)),
                              (observation, ("2026-12-16", "daily", "")),
                              (observation, ("2026-12-15", "daily", 4.0)),
                              (observation, ("2026-12", "weekly", 3.9))]:
                with self.subTest(args=args), self.assertRaises(sqlite3.IntegrityError):
                    db.execute(sql, args)
            self.assertEqual(db.execute("SELECT value, kind FROM forecast_values").fetchall(), [(3.4, "forecast")])

    def test_newer_schema_is_rejected_without_changes(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
            with self.assertRaisesRegex(ValueError, "Unsupported database schema version"):
                prepare_database(db)
            self.assertEqual(self.objects(db), [])
