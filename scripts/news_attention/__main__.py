"""python -m scripts.news_attention backfill ... or spikes ...; anything else goes to the switched-off search trial."""
import sys

from . import backfill, spikes
from .trial import main

COMMANDS = {"backfill": backfill.main, "spikes": spikes.main}

if __name__ == "__main__":
    if sys.argv[1:2] and sys.argv[1] in COMMANDS:
        sys.exit(COMMANDS[sys.argv[1]](sys.argv[2:]))
    main()
