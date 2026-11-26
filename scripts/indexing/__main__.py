"""Build or query the search indexes with uv run python -m scripts.indexing."""

import sys

from openai import APIConnectionError, APIStatusError

from .cli import main


if __name__ == "__main__":
    try:
        main()
    except APIStatusError as error:
        if error.code in {"insufficient_quota", "credit_balance_exhausted"}:
            sys.exit(f"OpenAI API credits unavailable ({error.code}). Check the linked API organization's "
                     "balance at https://platform.openai.com/settings/organization/billing/overview "
                     "and rerun the command.")
        sys.exit(f"OpenAI request failed (HTTP {error.status_code}, {error.code}). "
                 "After resolving the API error, rerun the command.")
    except APIConnectionError:
        sys.exit("Could not reach the OpenAI API. Check the connection and rerun the command.")
