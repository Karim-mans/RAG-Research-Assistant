"""Command-line tools for the research assistant."""

import os

# One worker for Chroma's vector index (its Rust library reads this when it first writes), set here because every
# process that opens the index imports this package first. With several, the rewrite of a changed vector can drop the
# link to one added at the same moment, and search never finds that one. Each process that opens an index applies its
# pending writes itself, so the API needs this as much as the daily run does.
os.environ.setdefault("RAYON_NUM_THREADS", "1")
