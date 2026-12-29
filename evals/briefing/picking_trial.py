"""Try the picking call alone on the development days, before a whole practice round is paid for.

    python -m evals.briefing.picking_trial ARCHIVE
        what each picking call would be shown and the most the trial could cost; nothing is called
    python -m evals.briefing.picking_trial ARCHIVE --most USD --yes [--times N] [--out FOLDER]
        the trial: one picking call for each run of each day that lists anything, all of them N times over (once unless
        told)
    ... --against RESULT
        beside each story, whether the development pass saved in the folder RESULT picked it

Each development day is replayed as a practice round replays it (replay.py), once with every source of the archive and
once with the nightly run's, and picking is asked as a night asks it: the same list, instructions, model and share of
the cap. Nothing is researched, written, checked or judged. A story counts as picked when an accepted pick names a document
or value it rests on, the rule a miss's cause goes by (causes.py). So a pick that names a release counts for every story
of that release, and whether the briefing then tells it is for a practice round to say. The stories are those a run is
scored on: required, held by its sources, and known to have been out on the day. The same list can be answered another
way each time, so one round may be lucky; each of `--times` rounds asks every list afresh, and they are counted apart.

The cost has a hard stop. Before each run's call the trial stops if what it has spent, with the most that run could cost
(`most_of`: every try of its call, within picking's share of the night's cap), could pass `--most`. Inside a run
the night's own spend record holds each try to its plan (money.NightSpend). The trial also stops at a refused key, a
reply from another model version, or FAILURES runs in a row whose call failed. It holds the archive's writer lock, so no
paid pass runs beside it.

What it did is saved after every run in a new folder under --out (briefing-eval/ beside the archive by default): each
run's list, picks and spend by its round, and trial.json; the report is printed and saved as report.txt. It reads the
development days alone. A paid trial waits for Karim's yes.
"""

import argparse
from contextlib import closing
from datetime import date
import json
import os
from pathlib import Path
import sys

from scripts.briefing import money, picking
from scripts.briefing.models import make_models
from scripts.briefing.night import summaries
from scripts.briefing.nightly import DRAFTS
from scripts.briefing.screening import model_input
from scripts.daily.checkout import Busy, archive_lock
from scripts.daily.spend import parse_cap
from scripts.gateway import openai_endpoint
from scripts.ingestion.availability import UNKNOWN
from scripts.ingestion.storage import ROOT
from scripts.rag_assistant.research_agent.utils.models import ANSWER_MODEL
from scripts.retrieval.corpus import corpus_path

from . import causes, paid, replay, run, scoring
from .copies import dated_copies
from .reference import HERE, ReferenceChanged, Refused

FAILURES = 2  # runs in a row


def replayed(days, archive, corpus, nightly):
    """[(day, kind, its list, the stories it is scored on)] for both runs of every day."""
    sources = {"archive": run.archive_sources(archive), "production": set(nightly)}
    with closing(paid.read_only(archive)) as db, closing(dated_copies(db)) as dated:
        return [(day, kind, replay.replay_list(db, corpus, date.fromisoformat(day["cutoff"]), sources[kind],
                                               version=f"replay-{day['cutoff']}-{kind}"),
                 scored_stories(day, kind, dated, nightly)) for day in days for kind in run.RUN_KINDS]


def scored_stories(day, kind, dated, nightly):
    """The entries of a day that a run of this kind is scored on."""
    stories = []
    for entry in day["items"]:
        level = run.entry_level(entry, dated, date.fromisoformat(day["cutoff"]))
        groups = run.entry_result(entry, level, [], None, nightly)["groups"]  # no items, so no judge is asked
        if entry["required"] and level != UNKNOWN and scoring.OWN_GROUP[kind] in groups:
            stories.append(entry)
    return stories


def most_of(payload):
    """The most the picking call of a list could cost: every try of it that picking's share holds."""
    if not any(payload.values()):
        return 0.0
    once = money.call_most(ANSWER_MODEL, picking.INSTRUCTIONS, model_input(payload), picking.MAX_OUTPUT_TOKENS)
    return once * min(len(money.WAITS) + 1, int((money.SHARES["picking"] + money.MARGIN) / once))


def fate(entry, listing, record):
    """"picked", "not picked" or "not on its list" for a story, from a run's list and picking record; "no answer" when
    the run has none."""
    records = causes.Records(None, None, set(), None, None, listing, None, {})
    evidence = causes.evidence_documents(entry)

    def holds(list_id):
        return causes.listed_document(records, list_id) in evidence or causes.names_figure(records, list_id, entry)
    if not any(holds(each["id"]) for part in ("documents", "figures") for each in listing[part]):
        return "not on its list"
    if record is None:
        return "no answer"
    return "picked" if any(holds(each) for pick in record["accepted"] for each in pick["rests_on"]) else "not picked"


def earlier_picks(result, day, kind):
    """(list, picking record) of a run that a development pass saved, either None when it has none."""
    here = run.run_store(Path(result) / "days", day["cutoff"], kind)
    listing = run.read_json(here.parent / "list.json")
    draft = run.read_json(here / DRAFTS / f"{listing['version']}.json") if listing else None
    return listing, (draft or {}).get("picking")


def dry_run(runs, told, times):
    """Print what each call would be shown and the most the trial could cost."""
    total = 0.0
    for day, kind, listing, stories in runs:
        payload, _ = picking.model_list(listing, told)
        most, documents = most_of(payload), payload["documents"]
        total += most
        says = sum("opening" in each or "summary" in each for each in documents)
        listed = sum(fate(entry, listing, None) != "not on its list" for entry in stories)
        print(f"{day['cutoff']} {kind}: {len(documents)} documents ({says} with a summary or opening words), "
              f"{len(payload['figures'])} figures, {listed} of {len(stories)} stories on the list; at most ${most:.4f}")
    print(f"At most ${total * times:.4f} in all, every try of every call at its most"
          + (f", over {times} rounds." if times > 1 else "."))


def folder_of(result, number, day, kind):
    """Where one run of a round is saved."""
    return run.run_store(result / f"round-{number}", day["cutoff"], kind).parent


def pick(listing, told, store, seen, transport=None):
    """The picking record of one list, asked as night.make_briefing asks it, in a night's spend record of its own."""
    spend = money.NightSpend(store, listing["day"])
    models = make_models(None, frozenset, spend, transport=transport, seen=seen)
    call = spend.paid_call("picking", models.pick, model=models.priced_as, max_output_tokens=picking.MAX_OUTPUT_TOKENS,
                           inputs=(models.name,), usable=picking.answered_picks)
    return picking.pick(listing, told, call)


def trial(runs, told, *, most, result, times=1, transport=None, about=None):
    """Ask each run's picking call, `times` over, and save it; returns the trial's record, `about` it included."""
    versions = paid.Versions(ANSWER_MODEL)
    done = {**(about or {}), "most": most, "rounds": times, "spent": 0.0, "state": "in progress", "stopped": None, "runs": []}

    def save():
        done["reported_versions"] = versions.record()
        write(result / "trial.json", done)

    save()
    failed = 0
    for number, (day, kind, listing, _) in ((number, each) for number in range(1, times + 1) for each in runs):
        named = f"{day['cutoff']} {kind}" + (f" of round {number}" if times > 1 else "")
        payload, _ = picking.model_list(listing, told)
        could = most_of(payload)
        if done["spent"] + could > most + money.MARGIN:
            done["stopped"] = (f"before {named}: ${done['spent']:.6f} is spent and its call could cost "
                               f"${could:.6f}, past the ${most} cap")
            break
        folder = folder_of(result, number, day, kind)
        store = folder / "store"
        store.mkdir(parents=True)
        write(folder / "list.json", listing)
        record = error = refused = None
        if any(payload.values()):  # as the night: a list with nothing on it asks nothing
            try:
                record = pick(listing, told, store, versions.briefing, transport)
            except Exception as raised:
                error, refused = f"{type(raised).__name__}: {raised}", run.key_refused(raised, "picking")
        write(folder / "picking.json", record)
        done["spent"] += money.NightSpend(store, listing["day"]).spent()
        done["runs"].append({"round": number, "day": day["cutoff"], "run": kind, "error": error})
        failed = failed + 1 if error else 0
        if why := refused or versions.stop or (failed >= FAILURES and f"{failed} calls in a row failed: {error}"):
            done["stopped"] = f"after {named}: {why}"
            break
        save()
    done["state"] = "stopped" if done["stopped"] else "complete"
    save()
    return done


def write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding="utf-8")


def report(done, runs, result, against=None):
    """What the trial picked, run by run, and how many of the scored stories each kind of run picked in each round."""
    asked = {(each["round"], each["day"], each["run"]): each["error"] for each in done["runs"]}
    lines, counts, before = [], {}, dict.fromkeys(run.RUN_KINDS, 0)
    for day, kind, listing, stories in runs:
        rounds = [number for number in range(1, done["rounds"] + 1) if (number, day["cutoff"], kind) in asked]
        if not rounds:
            continue
        titles = {each["id"]: each["title"] for each in listing["documents"]}
        records = {number: run.read_json(folder_of(result, number, day, kind) / "picking.json") for number in rounds}
        quiet = ", a day without news" if day.get("quiet_test") else ""
        lines += ["", f"{day['cutoff']} {kind}{quiet}"]
        for entry in stories:
            fates = [fate(entry, listing, records[number]) for number in rounds]
            line = f"  {', '.join(fates)}: {entry['id']}"
            if against:
                then_listed, then = earlier_picks(against, day, kind)
                earlier = fate(entry, then_listed, then) if then_listed else "no answer"
                before[kind] += earlier == "picked"
                line += f" (before: {earlier})"
            lines.append(line)
            for number, each in zip(rounds, fates):
                count = counts.setdefault((kind, number), {"stories": 0, "picked": 0, "without news": 0})
                count["stories"] += 1
                count["picked"] += each == "picked"
        for number in rounds:
            accepted, error = (records[number] or {}).get("accepted", []), asked[number, day["cutoff"], kind]
            if quiet:
                count = counts.setdefault((kind, number), {"stories": 0, "picked": 0, "without news": 0})
                count["without news"] += len(accepted)
            lines.append(f"  round {number}: " + (f"no answer ({error})" if error else f"{len(accepted)} picks"))
            lines += [f"    {each['id']}: {each['development']} [{'; '.join(titles.get(i) or i for i in each['rests_on'])}]"
                      for each in accepted]
    head = [f"Picking trial of instructions {picking.PROMPT_VERSION}: {done['state']}, ${done['spent']:.4f} spent of "
            f"at most ${done['most']}."]
    if done["stopped"]:
        head.append(f"It stopped {done['stopped']}. The figures below cover the runs it made.")
    for (kind, number), count in sorted(counts.items()):
        earlier = f" ({before[kind]} in {Path(against).name})" if against else ""
        head.append(f"{kind}, round {number}: picked {count['picked']} of {count['stories']} stories{earlier}; "
                    f"{count['without news']} picks on days without news, where none is right.")
    return "\n".join(head + lines)


def main(argv=None, *, folder=HERE, nightly=run.NIGHTLY, transport=None):
    parser = argparse.ArgumentParser(prog="python -m evals.briefing.picking_trial", description=__doc__.split("\n")[0])
    parser.add_argument("archive", type=Path, help="the archive to replay the days from, its passage corpus beside it")
    parser.add_argument("--most", type=parse_cap, help="the trial's hard cap in dollars")
    parser.add_argument("--times", type=int, choices=range(1, 6), default=1, help="how many rounds of every call (1 to 5)")
    parser.add_argument("--yes", action="store_true", help="make the paid calls (it waits for Karim's yes)")
    parser.add_argument("--out", type=Path, help="where the result goes (default: briefing-eval/ beside the archive)")
    parser.add_argument("--against", type=Path, metavar="RESULT", help="a development pass to compare the picks with")
    args = parser.parse_args(argv)
    repo, out, corpus = run.Repo(ROOT), args.out or args.archive.parent / "briefing-eval", corpus_path(args.archive)
    try:
        paid.separate_folder(args.archive, out)
        run.recent_archive(args.archive)
        if not corpus.is_file():
            raise Refused(f"there is no passage corpus at {corpus}")
        if args.against and not (args.against / "days").is_dir():
            raise Refused(f"there is no result at {args.against}")
        days, version = run.load_part("development", folder, model_name=ANSWER_MODEL, repo=repo)
        runs, told = replayed(days, args.archive, corpus, nightly), summaries(args.archive)
        dry_run(runs, told, args.times)
        missing = [flag for flag, given in (("--most USD", args.most), ("--yes", args.yes)) if not given]
        if missing:
            print(f"Not run: it needs {' and '.join(missing)}. Nothing was called.")
            return 2
        if not os.environ.get(setting := openai_endpoint()[1]):
            raise Refused(f"{setting} is not set")
        with archive_lock(args.archive):
            result = run.new_result(out, "picking")
            done = trial(runs, told, most=args.most, result=result, times=args.times, transport=transport,
                         about={"commit": repo.head(), "uncommitted": repo.changes_since("HEAD"),
                                "picking_prompt": picking.PROMPT_VERSION, "reference": version["version"]})
    except (Refused, ReferenceChanged, Busy) as refused:
        print(f"Not run: {str(refused).rstrip('.')}. Nothing was called.")
        return 2
    text = report(done, runs, result, args.against)
    (result / "report.txt").write_text(text + "\n", encoding="utf-8")
    print(f"Result: {result}\n{text}")
    return 1 if done["stopped"] else 0


if __name__ == "__main__":
    sys.exit(main())
