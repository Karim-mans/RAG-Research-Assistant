"""Pack the public index into a versioned bundle, install a bundle where the app runs, switch or roll back.

On the Mac: pack --archive data/public.sqlite3 --collection NAME --store DIR. Where the app runs:
install VERSION --store DIR --root DIR; rollback --root DIR; switch VERSION --root DIR; status --root DIR;
prune --root DIR, once the app has restarted on the current bundle, deletes all but current and previous, or, with
--rollback-to VERSION, all but current and that one;
publish --root DIR --public DIR writes the served bundle's public files, without the data series that may not be shown,
to where the web server reads them, and does the same for the publications kept; install, switch and
rollback do so too where RAG_API_PUBLIC_DIR names that folder, as it does in the API's container.
series off ID --root DIR --public DIR takes a data series off every published file at once, series on ID puts it back, and
series status lists them; the decision stays beside the bundles and holds for whatever is published later.
headlines on|off ID --root DIR --public DIR has the next nightly run read another outlet's headlines for the topic
pages, or takes them down at once (put on again, those of the last three days are back at once); headlines status
lists the outlets. None is on until switched on.
briefings on|off|status --root DIR --public DIR publishes the briefings of the nights after it, or keeps them as private
trials on the dashboard (scripts/briefing/publishing.py); briefings already published stay either way, and a trial made
while it was off is never published. Off until switched on, and `on --private DIR` is refused until the final test, the
nightly source coverage and ten trial nights allow it (scripts/deploy/briefing_ready.py).
briefings show DAY [--version N] prints a published briefing as the store keeps it; briefings correct DAY --file FILE
--note TEXT publishes FILE's items (`show`'s output, changed) as its next version with the note; briefings withdraw DAY
--reason TEXT replaces its text by the reason; briefings restore DAY --version N brings back version N. Each keeps the
earlier versions and is published at once (scripts/briefing/corrections.py).
audit --root DIR --public DIR [--private DIR] checks every file a visitor can fetch: that it belongs to a listed feature,
that each series in it is registered, shown and credited, and that nothing private is in it (scripts/deploy/audit.py).
The store is a folder for now; the private S3 bucket comes later. Nothing here calls a paid API, but
Chroma rebuilds the collection's embedding function from its saved settings, which reads OPENAI_API_KEY.
"""

import argparse
from datetime import datetime, UTC
import json
import os
from pathlib import Path
import sqlite3
from time import perf_counter

import chromadb
from dotenv import load_dotenv

from scripts.briefing import corrections, published, publishing as briefing_publishing
from scripts.headlines import strip
from scripts.news_attention import meter
from scripts.ingestion.storage import ROOT
from scripts.sources.permissions import permissions, switch as switch_series
from scripts.sources.registry import REGISTRY

from . import briefing_ready, bundle
from .audit import problems, public_files
from .publish import publish, publish_lock, withdraw


def main(argv=None):
    parser = argparse.ArgumentParser(prog="uv run python -m scripts.deploy", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    actions = parser.add_subparsers(dest="action", required=True)
    pack = actions.add_parser("pack", help="Pack an index into a bundle and put it in the store (on the Mac)")
    pack.add_argument("--archive", type=Path, required=True,
                      help="Archive path the index's corpus and keyword index are named after")
    pack.add_argument("--chroma-dir", type=Path, default=ROOT / "data/chroma")
    pack.add_argument("--collection", required=True)
    pack.add_argument("--version", default=datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ"))
    pack.add_argument("--work-dir", type=Path, help="Where to build the bundle (default: the system temp folder)")
    install = actions.add_parser("install", help="Fetch, check and serve a bundle")
    install.add_argument("version")
    for action in (pack, install):
        action.add_argument("--store", type=Path, required=True, help="Bundle store folder")
    to_public = actions.add_parser("publish", help="Put the served bundle's public files where the web server reads them")
    switch = actions.add_parser("switch", help="Serve an installed bundle")
    switch.add_argument("version")
    rollback = actions.add_parser("rollback", help="Serve the previous bundle again")
    status = actions.add_parser("status", help="Show the current and previous bundles")
    prune = actions.add_parser("prune", help="Delete bundles other than current and previous (after the app restarts)")
    prune.add_argument("--rollback-to", metavar="VERSION", help="Keep this bundle, if installed, as the previous one")
    series = actions.add_parser("series", help="Take data series off the site, or put them back")
    series.add_argument("state", choices=("off", "on", "status"))
    series.add_argument("ids", nargs="*", metavar="ID", help="Series IDs, as `series status` lists them")
    headlines = actions.add_parser("headlines", help="Show or take down another outlet's headlines")
    headlines.add_argument("state", choices=("off", "on", "status"))
    headlines.add_argument("ids", nargs="*", metavar="ID", help="Outlet IDs, as `headlines status` lists them")
    news_meter = actions.add_parser("news-meter", help="Show or take down the Oil and Gas pages' news meter")
    news_meter.add_argument("state", choices=("off", "on", "status"))
    briefings = actions.add_parser("briefings", help="Publish the next nights' briefings, or keep them as private trials")
    briefings.add_argument("state", choices=("off", "on", "status", "show", "correct", "withdraw", "restore"))
    briefings.add_argument("day", nargs="?", help="The briefing's day, YYYY-MM-DD (show, correct, withdraw, restore)")
    briefings.add_argument("--file", type=Path, help="correct: the briefing with its items corrected, as JSON")
    briefings.add_argument("--note", help="correct: what the correction changes, shown on the page")
    briefings.add_argument("--reason", help="withdraw: why it was withdrawn, shown on the page")
    briefings.add_argument("--version", type=int, dest="number", help="show, restore: the version")
    briefings.add_argument("--private", type=Path, help="on: the private briefing store beside the archive, whose trial "
                                                        "nights are counted")
    audit = actions.add_parser("audit", help="Check the public folder for unlisted files, uncredited series and private data")
    audit.add_argument("--private", type=Path, help="The private briefing store beside the archive, whose trials are "
                                                    "looked for (default: none)")
    for action in (install, switch, rollback, status, prune, to_public, series, headlines, news_meter, briefings, audit):
        action.add_argument("--root", type=Path, required=True, help="Folder the app serves its index from")
    for action in (install, switch, rollback, to_public, series, headlines, news_meter, briefings, audit):
        action.add_argument("--public", type=Path,
                            help="Folder the web server hands out (default: RAG_API_PUBLIC_DIR)")
    for action in (pack, install, switch, rollback, to_public, series, headlines, news_meter, briefings, audit):
        action.add_argument("--registry", type=Path, default=REGISTRY,
                            help="Source registry marking the publishers that may be served (default: sources.json)")
    args = parser.parse_args(argv)

    load_dotenv(ROOT / ".env")
    public = getattr(args, "public", None) or os.getenv("RAG_API_PUBLIC_DIR")
    if args.action in ("publish", "audit") and not public:
        parser.error("Name the folder the web server hands out: --public, or RAG_API_PUBLIC_DIR.")
    if args.action == "series":
        change_series(parser, args, public)
        return
    if args.action == "headlines":
        change_headlines(parser, args, public)
        return
    if args.action == "briefings":
        change_briefings(parser, args, public)
        return
    if args.action == "news-meter":
        change_news_meter(parser, args, public)
        return
    if args.action == "audit":
        if found := problems(public, args.root, private=args.private, registry=args.registry):
            parser.exit(1, "".join(f"{line}\n" for line in found))
        private = "nothing private was found" if args.private else \
            "no private text was found besides trial briefings, which were not looked for (name --private)"
        print(f"{public} passed: {len(public_files(public))} files checked; every file belongs to a listed feature, "
              f"every series in it is shown with a credit, and {private}.")
        return
    if args.action in ("pack", "install") and not os.getenv("OPENAI_API_KEY"):
        parser.error("Chroma needs OPENAI_API_KEY set to open the collection (no API call is made).")
    try:
        if args.action == "pack":
            index = bundle.Index(args.archive, args.chroma_dir, args.collection)
            manifest = bundle.pack(index, bundle.FolderStore(args.store), args.version,
                                    registry=args.registry, work_dir=args.work_dir)
            print(f"Packed {manifest.passage_count:,} passages of {', '.join(manifest.publishers)} as "
                  f"{manifest.version} ({manifest.bundle_bytes / 1e6:,.1f} MB); unpacked and checked.")
        elif args.action == "install":
            manifest = bundle.install(bundle.FolderStore(args.store), args.version, args.root,
                                      registry=args.registry)
            print(f"Serving {manifest.version}: {manifest.passage_count:,} passages.")
        elif args.action == "switch":
            bundle.switch(args.root, args.version)
            print(f"Serving {args.version}.")
        elif args.action == "rollback":
            bundle.rollback(args.root)
            print(f"Rolled back; serving {bundle.status(args.root)['current']}.")
        elif args.action == "prune":
            removed = bundle.prune(args.root, rollback_to=args.rollback_to)
            print(f"Deleted {', '.join(removed)}." if removed else "Nothing to delete.")
        elif args.action == "status":
            print("\n".join(f"{name}: {version or 'none'}" for name, version in bundle.status(args.root).items()))
        if args.action in ("install", "switch", "rollback", "publish") and public:
            names = publish(args.root, public, registry=args.registry)
            print(f"Published {len(names)} files of {bundle.status(args.root)['current']}.")
    except bundle.BundleError as error:
        parser.exit(1, f"{error}\n")
    except (OSError, sqlite3.Error, chromadb.errors.NotFoundError) as error:
        parser.exit(1, f"Could not read the index or the store: {error}\n")


def check_ids(parser, args, public, known, one, all_):
    if not args.ids:
        parser.error(f"Name {one}. The {all_} are {', '.join(known)}.")
    if unknown := sorted(set(args.ids) - set(known)):
        parser.error(f"Unknown {all_}: {', '.join(unknown)}. The {all_} are {', '.join(known)}.")
    if not public:
        parser.error("Name the folder the web server hands out: --public, or RAG_API_PUBLIC_DIR.")


def change_headlines(parser, args, public):
    outlets = strip.outlets(args.registry)
    if args.state != "status":
        check_ids(parser, args, public, outlets, "an outlet", "outlets")
        now = datetime.now(UTC).isoformat(timespec="seconds")
        try:
            with publish_lock(args.root):
                try:
                    strip.switch(args.root, args.ids, on=args.state == "on", now=now)
                    strip.publish(args.root, public, registry=args.registry)
                except OSError:
                    strip.withdraw(public)
                    raise
        except OSError as error:
            parser.exit(1, "Not finished, so an outlet switched off may come back or still be shown. Run this again. "
                           f"{error}\n")
        print("Saved. The next nightly run reads the outlet; headlines of the last three days are shown at once."
              if args.state == "on" else "Saved, and its headlines are down.")
    on = strip.switched_on(args.root)
    for each in outlets.values():
        print(f"{each.id:<22}{'on' if each.id in on else 'off':<13}{each.outlet}")


def change_news_meter(parser, args, public):
    """The meter's half of `site.sh news-on` and `news-off`, which also set what the nightly run reads."""
    if args.state != "status":
        if not public:
            parser.error("Name the folder the web server hands out: --public, or RAG_API_PUBLIC_DIR.")
        try:
            with publish_lock(args.root):
                try:
                    meter.switch(args.root, on=args.state == "on", now=datetime.now(UTC).isoformat(timespec="seconds"))
                    meter.publish(args.root, public, registry=args.registry)
                except OSError:
                    meter.withdraw(public)
                    raise
        except OSError as error:
            parser.exit(1, f"Not finished, so the meter may still be shown or still be missing. Run this again. {error}\n")
    print(f"The news meter is {'on' if meter.switched_on(args.root) else 'off'}.")


def change_briefings(parser, args, public):
    """Save the publishing setting, or change a published briefing, and write the public copy again; neither a deploy
    nor a restart is needed."""
    if args.state in ("show", "correct", "withdraw", "restore") and not args.day:
        parser.error(f"Name the briefing's day: briefings {args.state} YYYY-MM-DD.")
    if args.state == "show":
        try:
            record = corrections.version(args.root, args.day, args.number) if args.number is not None else \
                corrections.current(args.root, args.day)
        except corrections.CorrectionError as error:
            parser.exit(1, f"{error}\n")
        print(json.dumps(record, ensure_ascii=False, indent=1))
        return
    if args.state != "status":
        if not public:
            parser.error("Name the folder the web server hands out: --public, or RAG_API_PUBLIC_DIR.")
        if args.state == "on":
            check_ready(parser, args)
        try:
            with publish_lock(args.root):
                if args.state in ("on", "off"):
                    briefing_publishing.switch(args.root, on=args.state == "on")
                else:
                    try:
                        print(change_briefing(parser, args))
                    except corrections.AlreadyDone as error:
                        # A run whose public write failed saved the change; this one finishes it.
                        print(f"Nothing to change in the store: {error} The public copy was written again.")
                published.write_public(args.root, public, args.registry)
        except corrections.CorrectionError as error:
            parser.exit(1, f"Nothing changed: {error}\n")
        except OSError as error:
            parser.exit(1, f"Not finished: {error}. Run this again.\n")
    for each in published.skipped(args.root):
        print(f"Left out of the public copy: {each['file']}, because {each['problem']}.")
    on = briefing_publishing.is_on(args.root)
    print("Publishing briefings is on: the nights from now on publish their briefing. Trials made before stay private."
          if on else "Publishing briefings is off: nights make private trials for the dashboard. Briefings already "
                     "published stay as they are.")


def check_ready(parser, args):
    """Stop, saying what is missing, unless briefings may be published (briefing_ready.py)."""
    # Imported here: only this command needs to know what the nightly run collects.
    from scripts.daily.run import DAILY_SOURCES, PAUSED_SOURCES

    if not args.private:
        parser.error("Name the private briefing store, whose trial nights are counted: --private.")
    if missing := briefing_ready.problems(args.private, nightly=set(DAILY_SOURCES) - set(PAUSED_SOURCES)):
        parser.exit(1, "Nothing changed: briefings may not be published yet.\n"
                    + "".join(f"- {each[0].upper()}{each[1:]}.\n" for each in missing))
    if how := briefing_ready.how_completed():
        print(f"{how}.")


def change_briefing(parser, args):
    """Correct, withdraw or restore the day's briefing; returns what was done."""
    at = datetime.now(UTC).isoformat(timespec="seconds")
    if args.state == "correct":
        if not args.file:
            parser.error("Give the corrected briefing with --file, as `briefings show` prints it.")
        try:
            items = json.loads(args.file.read_text(encoding="utf-8")).get("items")
        except (OSError, ValueError, AttributeError) as error:
            raise corrections.CorrectionError(f"{args.file} cannot be read as a briefing: {error}") from error
        made = corrections.correct(args.root, args.day, items, note=args.note, at=at)
    elif args.state == "withdraw":
        made = corrections.withdraw(args.root, args.day, reason=args.reason, at=at)
    else:
        if args.number is None:
            parser.error("Choose the version to bring back with --version.")
        made = corrections.restore(args.root, args.day, args.number, at=at)
    return (f"The briefing of {args.day} is now version {made['version']} ({made['history'][-1]['change']}); "
            "the public copy was written again.")


def change_series(parser, args, public):
    terms = permissions(args.root, args.registry).terms
    if args.state != "status":
        check_ids(parser, args, public, terms, "a series", "series")
        save_and_publish(parser, args, public)
    now = permissions(args.root, args.registry)
    for each in terms.values():
        state = "off" if each.id in now.off else "shown" if each.show else "not allowed"
        print(f"{each.id:<22}{state:<13}{each.label}")


def save_and_publish(parser, args, public):
    started = perf_counter()
    try:
        with publish_lock(args.root):
            switch_series(args.root, args.ids, off=args.state == "off", registry=args.registry)
    except OSError as error:
        parser.exit(1, f"The decision could not be saved, so nothing has changed: {error}\n")
    try:
        publish(args.root, public, registry=args.registry)
    except (bundle.BundleError, OSError) as error:
        if args.state == "off":  # fail closed: no publication may go on showing it
            try:
                withdraw(args.root, public)
            except OSError as also:
                parser.exit(1, f"The decision is saved, but the published files could not be replaced or taken down, "
                               f"so a series that is off may still be shown. Run this again. {error}; {also}\n")
            parser.exit(1, f"The decision is saved, but the published files could not all be replaced, so the forecast "
                           f"files and the briefings are taken down until a publish succeeds. Run this again. {error}\n")
        parser.exit(1, f"The decision is saved, but the published files were not all replaced, so a series switched on "
                       f"may not be shown yet. Run this again. {error}\n")
    print(f"Saved, and every publication replaced in {perf_counter() - started:.1f} seconds.")
