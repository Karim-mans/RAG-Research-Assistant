"""The anonymised visitor ID: what the event store and the per-visitor limit know of a visitor instead of an address.

An HMAC of the address under a secret key held in the server's secrets (RAG_API_VISITOR_KEY). The same address
gives the same ID on every day, so returning visitors can be counted, while without the key nobody can test the
2^32 IPv4 addresses against an ID, as they could against a plain hash. The address itself is never stored.
"""

import hashlib
import hmac


def visitor_id(address: str, key: str) -> str:
    """16 hex characters (64 bits): plenty to tell this site's visitors apart, too short to be worth reversing."""
    if not key:
        raise ValueError("visitor_id needs a secret key.")
    return hmac.new(key.encode(), address.encode(), hashlib.sha256).hexdigest()[:16]
