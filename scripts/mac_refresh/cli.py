"""Refresh STEO and Ofgem from the Mac: check the server's archive out, collect, check it back in.

Copies the server's archive to --db (the Mac's own archive is backed up first), runs the eia_steo and ofgem
collectors from their resume checkpoints with PDF table extraction (hours for a long backlog), then uploads the
result; the server backs up its archive before the upload replaces it. The daily run waits while the archive is
checked out. If a collector fails, nothing is uploaded and the archive is released.

--release drops a check-out left by a refresh that crashed, without uploading. Use it only once you know that
refresh is no longer running.

The server is reached as a path (--server-archive), for example on a mounted disk; a remote transport is the seam
in scripts/daily/checkout.py (Server) once the server exists.
"""

import argparse
from pathlib import Path

from scripts.daily.checkout import Busy, CheckedOut, Damaged, Diverged, LocalServer, back_up, current_checkout, describe, stamp
from scripts.ingestion.storage import ROOT

from .refresh import CHECKOUT_SUFFIX, KEEP_CHECKOUT_BACKUPS, refresh


def main(argv=None):
    parser = argparse.ArgumentParser(prog="uv run python -m scripts.mac_refresh", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--server-archive", type=Path, required=True, help="The server's archive")
    parser.add_argument("--db", type=Path, default=ROOT / "data/eia.sqlite3",
                        help="The Mac's archive, replaced by the checked-out copy (backed up first)")
    parser.add_argument("--release", action="store_true",
                        help="Drop a check-out left by a crashed refresh, without uploading")
    args = parser.parse_args(argv)
    server = LocalServer(args.server_archive)
    if not args.server_archive.is_file():
        parser.error(f"The server's archive does not exist: {args.server_archive}")
    if args.release:
        held = current_checkout(args.server_archive)
        if not held:
            parser.exit(0, "The archive is not checked out.\n")
        server.release()
        print(f"Released the archive, {describe(held)}; nothing was uploaded.")
        return
    if args.db.is_file():
        print(f"Backed up the Mac's archive to {back_up(args.db, stamp(), CHECKOUT_SUFFIX, KEEP_CHECKOUT_BACKUPS)}.")
    try:
        result = refresh(server, args.db)
    except (Busy, CheckedOut, Damaged, Diverged) as error:
        parser.exit(2, "\n".join([str(error), *getattr(error, "__notes__", [])]) + "\n")
    print(f"Checked the archive in; the server's previous archive is backed up at {result['backup']}.")
