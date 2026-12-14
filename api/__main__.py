"""Serve the API: uv run python -m api [--host HOST] [--port PORT] [--forwarded-allow-ips IPS].

Settings come from the environment (api/config.py). Behind the proxy, --forwarded-allow-ips names the proxy's
address, so X-Forwarded-For is read as the visitor's address only when the proxy sent it.
"""

import argparse

from dotenv import load_dotenv
import uvicorn

from .app import create_app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--forwarded-allow-ips", default="127.0.0.1",
                        help="Addresses whose X-Forwarded-For header is trusted (comma-separated); never '*'.")
    args = parser.parse_args()
    load_dotenv()
    # One process only: it holds the Chroma index, and runs share it on threads (separate workers ran out of memory).
    # No access log: it would write each visitor's IP address, which the site never keeps (api/visitors.py).
    uvicorn.run(create_app(), host=args.host, port=args.port, workers=1, access_log=False,
                proxy_headers=True, forwarded_allow_ips=args.forwarded_allow_ips)


if __name__ == "__main__":
    main()
