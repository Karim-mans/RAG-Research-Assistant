"""Serve the API: uv run python -m api [--host HOST] [--port PORT] [--forwarded-allow-ips IPS].

Settings come from the environment (api/config.py). Behind the proxy, --forwarded-allow-ips names the proxy's
address, so X-Forwarded-For is read as the visitor's address only when the proxy sent it.
"""

import argparse
from functools import partial
import threading

from dotenv import load_dotenv
import uvicorn

from .app import create_app
from .config import from_environment
from .retention import reduce_old_records, run_daily


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--forwarded-allow-ips", default="127.0.0.1",
                        help="Addresses whose X-Forwarded-For header is trusted (comma-separated); never '*'.")
    args = parser.parse_args()
    load_dotenv()
    # Text older than 90 days is reduced to counts once a day, on a thread of this process (api/retention.py).
    settings = from_environment()
    job = partial(reduce_old_records, settings.event_store, settings.run_store)
    threading.Thread(target=run_daily, args=(job, threading.Event()), daemon=True).start()
    # One process only: it holds the Chroma index, and runs share it on threads (separate workers ran out of memory).
    # No access log: it would write each visitor's IP address, which the site never keeps (api/visitors.py).
    uvicorn.run(create_app(settings), host=args.host, port=args.port, workers=1, access_log=False,
                proxy_headers=True, forwarded_allow_ips=args.forwarded_allow_ips)


if __name__ == "__main__":
    main()
