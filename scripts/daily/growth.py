"""Stop a run before it pays to embed a corpus that has grown more than a release explains.

A collector that starts saving the wrong files fails no other check: the spend cap stops the run, but only after the
money is spent, and again every night after. Growth is measured against the served index, the last one that passed
every check, so a paused run does not become the next night's baseline.
"""

from contextlib import closing
import sqlite3

# The largest ordinary nights are Ofgem's quarterly price cap (about 12,000 passages, 9,400 of them in one workbook)
# and a STEO edition (about 4,100), so a pause needs more than both together.
ALERT_PASSAGES = 5_000
PAUSE_PASSAGES = 25_000
PAUSE_FILE_PASSAGES = 15_000


class GrowthPaused(RuntimeError):
    """The corpus grew past a limit. Nothing has been embedded."""


def new_passages(corpus, served, publishers):
    """The passages that are new or changed since the served index, per saved file as (snapshot, count), largest
    first. Only publishers the public index may hold are counted: the served index never has the others."""
    marks = ", ".join("?" * len(publishers))
    with closing(sqlite3.connect(corpus)) as db:
        db.execute("ATTACH ? AS served", (str(served),))
        return db.execute(f"""
            SELECT p.snapshot_id, count(*) AS n FROM passages AS p
            JOIN releases AS r ON r.snapshot_id = p.snapshot_id
            LEFT JOIN served.passages AS s ON s.id = p.id
            WHERE r.source_id IN ({marks}) AND s.text IS NOT p.text
            GROUP BY p.snapshot_id ORDER BY n DESC""", sorted(publishers)).fetchall()


def describe_files(archive, files):
    """The largest files by their web address, for the email."""
    with closing(sqlite3.connect(archive)) as db:
        return "; ".join(
            f"{n:,} from {db.execute('SELECT url FROM snapshots WHERE id = ?', (snapshot,)).fetchone()[0]}"
            for snapshot, n in files[:3])


def check_growth(archive, corpus, served, publishers, *, allow=False):
    """(new passages, warning or None). Raises GrowthPaused past a limit, unless growth is allowed for this run."""
    files = new_passages(corpus, served, publishers)
    total = sum(n for _, n in files)
    if total <= ALERT_PASSAGES:
        return total, None
    grown = f"The corpus gained {total:,} new or changed passages. Largest: {describe_files(archive, files)}"
    if not allow and (total > PAUSE_PASSAGES or files[0][1] > PAUSE_FILE_PASSAGES):
        raise GrowthPaused(f"{grown}. Nothing was embedded: the limits are {PAUSE_PASSAGES:,} in all and "
                           f"{PAUSE_FILE_PASSAGES:,} in one file. If the files belong in the index, run once by hand "
                           "with growth allowed (docs/aws.md)")
    return total, grown
