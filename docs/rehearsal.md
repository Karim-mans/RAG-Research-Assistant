# Failure, recovery and permissions rehearsal

What a visitor sees when something breaks, with every feature on (headlines, published briefings, the news meter, approved events, the Economy pages), and the checks that nothing is public that should not be. Everything here ran on a local copy: the real nightly run with fake collectors and a fake model, the real publish step and the real off switch, temporary folders, and the fake site in a browser. No paid call, no server, no bucket and no live archive. What Karim does when one of these happens on the server is in [Running the site on AWS](aws.md#when-something-fails).

Rehearsed on 2026-12-23. The tests that back each row:

- **Nightly run:** `tests/test_rehearsal.py`. Nights of December 2026. After every step, a visitor's view is checked. The pointer must name one complete publication, made exactly from one installed bundle, and every file in it must answer by its address. The status file, headlines, briefings and meter must be in place. The public folder must pass its check ([below](#what-may-be-public)).
- **Open pages:** `web/e2e/rehearsal.spec.ts`, against the fake site, on computer and phone sizes. Pages are opened before each step. Afterwards the open Explorer must still change series within its own publication. Latest changes, reloaded, must show its content and say how the night went. No page error is allowed. Only the parts that need the API may show an error, and only while the API is down.
- **Earlier tests these rest on:** `tests/test_section_status.py`, `tests/test_publish.py`, `tests/test_series_switch.py`, `tests/test_restored_archive.py`, `tests/test_aws_start.py`, `tests/test_aws_server.py`, `tests/test_aws_backup.py`, `web/e2e/switch.spec.ts` and `web/e2e/paused.spec.ts`.

## Nights and failures

| Case | Expected | Seen |
| --- | --- | --- |
| Normal night | The new bundle is served. Explorer, forecast changes and new documents say "Updated". The briefing is "held" while no briefing models are on. Open pages keep their publication until they reload. | As expected. A page open before the switch changed series without showing the next publication's data; a reload showed it, "Updated Last change 8 May 2026". |
| Quiet night | The same bundle's files are served. Sections say "Nothing new" with tonight's check and the last change's date. | As expected: "Nothing new", last changed 15 December, checked 16 December. |
| Failed night (staging fails: no disk space) | The bundle served before keeps serving. Every rebuilt section says "Update failed. This is the last good version." The next good night recovers. | As expected. Night 17 served a new bundle and said "Updated". |
| Each daily source failing alone (all 12) | The night is partial: the index switches and the rest is published. Sections that rest on the failed source say "Partly updated", "Partly checked" or "Failed"; the others say "Updated" or "Nothing new". The briefing stays "held". | As expected for every source. One finding: when EIA's news fails, the briefing's list is quiet, so its state follows its sources ("Partly checked") instead of "held". This is correct behaviour and is now written into the test. The browser case is a night on which the source failed and nothing else was new, so it switches nothing: New documents says "Partly checked", or "Nothing new" when the source is EIA's data API, which feeds only the Explorer. A partial night that does switch is seen in the browser only as a normal switch. |
| Run killed before its switch (`os._exit(137)` at the backup) | Nothing a visitor sees changes, and the status file is not written. Pages call a section late after 36 hours. | As expected: same publication, status file byte-identical. "Late" after 36 hours is the pages' own rule, tested in `web/src/SectionDate.test.tsx`; this rehearsal did not wait for it. |
| Run killed between its switch and its publish | The earlier publication keeps serving, and the next start publishes the new bundle. | As expected, in the nightly run and in the browser: open pages kept the earlier publication, and after the start a reload showed the new one. |
| Run killed while publishing (at the third file written) | A half-written hidden copy is left that no address reaches. The pointer still names one complete publication. The next start removes the copy and publishes. | As expected. The public folder check passes with the copy present, because it is hidden. In the browser, pages kept working before and after the start. |
| API fails to start (after a run, a deploy or a rollback; the browser has one case for all three, a plain 502) | The web server stays up and its pages work. The Research Assistant, Shared Research and investigations show an error, not the nightly pause. The next start recovers. | As expected in the browser. Latest changes and the Explorer worked. The only alerts were "Investigations cannot be reached right now." /answers said the shared answers could not be loaded. After the start, the shared answer was listed. The server script side is `tests/test_aws_start.py` (web server never stopped, the pause ends, the next start recovers). |
| Archive restored from a night's backup | The pages are unchanged (they come from the bundle, not the archive). The next night serves an index built from the restored archive, and the restore note is cleared. | As expected. Restoring runs and briefings (`restore.sh`) is covered by `tests/test_aws_backup.py`. A restore brings back the briefings as they were that day, which [aws.md](aws.md#daily-backup) already warns about. |
| Rollback | The previous bundle's files are served. The status file and briefings are not moved. A page reloaded after it says "Earlier version". Running it again undoes it. | As expected. |

## What may be public

`python -m scripts.deploy audit --root DIR --public DIR [--private DIR]` (`scripts/deploy/audit.py`) checks every file a visitor can fetch. It makes no change and calls nothing paid.

- **The folders:** a named folder that does not exist or is a file fails, and so do a `--root` with no current bundle and a `--private` with no `drafts` folder, since a mistyped folder would otherwise find nothing and pass. A public folder without `forecasts/current.json` fails too: an empty folder, such as the image's own `/srv/public` in a container started without the mount, would otherwise pass. The passing line says how many files were checked. Without `--private`, trial briefings are not looked for, and the passing line says so; each draft there that cannot be read fails, since its trial could not be looked for.
- **Decisions:** what a saved decision took down must not be public: headlines of an outlet that is not switched on, any headlines while a series may not be quoted, a news meter with topics while it is switched off, and the text of a briefing whose stored version is withdrawn, in its current or any earlier public version. The publish step takes these down; the check catches a publish that did not.

- **Listed features:** every file must belong to a feature the check lists. These are the Explorer, Latest changes, the Economy pages, replay events, section dates and credits, the pointer, the status file, headlines, the news meter, the paused notice and briefings. A file the list does not name fails, wherever it is, including a folder in `forecasts/` that is not named like a publication. Hidden copies still being written are not counted, because no address reaches them.
- **Series:** every series whose values a file holds must have a registry entry and may be shown now. In a publication, its `series.json` must give it a credit; the meter carries its own credit, and a briefing's figures take the registry's credit line. A figure in a briefing that names no known series fails.
- **Private matter:** none of these may appear in any file:
  - a trial briefing, found by its format, its private fields, or a sentence or claim from a draft that was never published (a corrected briefing's earlier versions count as published);
  - an event that is not as Karim approved it, apart from what the publish step may leave out: series not shown now, their reasons, and EIA's words while they may not be quoted;
  - a forecast row other than the Treasury's average, highest and lowest;
  - a document from a publisher kept off the public index, which includes the Bank of England's minutes and summaries (`boe`). A link to a Bank of England page is not counted, because Bank Rate's figures link to its decisions;
  - a key, found by its form (OpenAI, AWS, GitHub, Slack, Google and private-key blocks), by a field named like one, or by the value of a key the environment holds. The last needs the provider keys in the environment the check runs in; `series.sh` starts its container without them, so run that way it skips this rule. No key is printed: one in a problem line is replaced by `[a key]` or `[the value of NAME]`, and a name the check did not expect (a file, publisher, series, event, row or field) is cut when longer than 20 characters.

A file of an unexpected shape (a list where an object belongs, a field that is empty or of the wrong type) gets a problem line, and the other files are still checked. An unscored accuracy block only names the series it will be compared with, so that series needs no credit there; a scored one holds errors worked out from its values, so it does.

It does not find everything that should not be public: a forecaster's row held beside `targets` or under `projections`, an unexpected extra field, a server error text in `status.json`, the content of a linked folder, and keys of forms it does not know. The publish step already leaves out unexpected fields in the Economy files, so these need a second fault.

The check passed on the public folder after every rehearsal step, on the fake site with publishing off and on, and after every series was switched off and on. The fixtures for the series sweep have no events file, so the case of an approved event with one of its series switched off is a separate test. `tests/test_public_audit.py` shows each failing case.

**Each series switched off in turn** (`tests/test_series_sweep.py`). All 22 registered series were tested. Each series gets a value no other file holds, placed wherever the fixtures carry it:

- its own file;
- the latest observations of the outlook series beside it;
- its block in the inflation or rates file;
- the published briefing and that briefing's earlier version (the daily Henry Hub price);
- the meter's weeks (the daily Brent and Henry Hub prices).

The value was present in three kept publications (current, previous and an older one). All three bundles hold the same values, so the test shows the value gone from every publication, not from which one it came. After `series off`, it was in no file under the public folder, hidden ones included. A rollback to a bundle that holds the value did not bring it back. After `series on`, the current and the previous publication, the briefings and the meter held it again in the same files as before. An older publication is left without it: only pages already open read it, until its 48 hours are over.

## Not covered here

- **The server itself:** Docker, Caddy on the real disk, systemd timers, CloudWatch alarms and the failure email. These belong to ticket I3, which needs Karim's yes.
- **Real data:** a lost data disk, which the guide also lists as not rehearsed, and a restore from the bucket.
- **Outside the public folder:** the Research Assistant, the MCP search and saved answers are not part of the check. The off switch for EIA's text there is tested in `tests/test_withheld_text.py`.
- **Values derived from a series:** derived values such as card percentages and report sentences are searched for in `tests/test_series_switch.py` for the series that have them, not by the sweep.
- **Headlines:** the headline strip is checked only for Bank of England minutes, keys and the outlets switched on, not for what its headlines say. It is other outlets' text under their own licences.
