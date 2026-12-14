"""Check the server's archive out, run the STEO and Ofgem collectors on the copy, and check it back in.

The collectors extract the tables in their new PDFs, which is why this runs on the Mac: on the server it would be too
slow and memory-hungry. While the archive is checked out the daily run waits. A failed collection or a refused
check-in uploads nothing and releases the archive, so the daily run carries on from the archive as it was; the
Mac's copy keeps what was collected.
"""

from datetime import date
import socket

from scripts.ingestion.cli import refresh as collect

MAC_SOURCES = ("eia_steo", "ofgem")
KEEP_CHECKOUT_BACKUPS = 2
CHECKOUT_SUFFIX = "-before-checkout.sqlite3"


def refresh(server, archive, *, holder=None, today=None):
    """Return the check-out and the server's backup of the archive the upload replaced."""
    held = server.check_out(holder or socket.gethostname(), archive)
    try:
        for source in MAC_SOURCES:
            # A local run, as before the server: the licence gate applies to what the server collects itself.
            collect(source, None, today or date.today(), archive)
        backup = server.check_in(archive, held)
    except BaseException as error:
        server.release(held)  # only if this check-out still holds it, so the original error is the one raised
        error.add_note(f"Nothing was uploaded and the archive was released. What was collected stays only on the "
                       f"Mac, in {archive}, and the next check-out overwrites it (the Mac keeps only its last "
                       f"{KEEP_CHECKOUT_BACKUPS} backups, in backups/ beside it).")
        raise
    return {"checkout": held, "backup": backup}
