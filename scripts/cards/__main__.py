"""Write the new-today cards file by hand: python -m scripts.cards --out PATH [--archive PATH]."""

import argparse
from pathlib import Path

from scripts.cards.new_today import write_new_today
from scripts.ingestion.storage import ROOT


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=ROOT / "data" / "eia.sqlite3")
    parser.add_argument("--records", type=Path, help="daily run records (default: daily-runs beside the archive)")
    parser.add_argument("--out", type=Path, required=True, help="where to write the cards file")
    args = parser.parse_args()
    out = write_new_today(args.archive, args.records or args.archive.parent / "daily-runs", args.out)
    print(f"Wrote {out}.")


if __name__ == "__main__":
    main()
