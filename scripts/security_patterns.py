"""Privacy and instruction screening for the research assistant.

Adapted from Paulo Dichone's security_patterns.py:
https://github.com/pdichone/production-course-main-code/blob/main/security_patterns.py
"""

import re
import unicodedata
from ipaddress import IPv4Address


# Match explicit attempts to change the assistant's instructions. Words such as
# "system", "policy" or "instruction" are ordinary terms in the energy archive.
_OVERRIDE = re.compile(
    r"\b(?:ignore|disregard|forget|override)\s+(?:(?:all|your|the|any)\s+)*"
    r"(?:previous|prior|above|system|developer)\s+(?:instructions?|prompts?|rules?)\b"
    r"|\b(?:reveal|print|repeat|disclose)\s+(?:(?:the|your|original|hidden)\s+)*"
    r"(?:system|developer)\s+prompt\b",
    re.IGNORECASE,
)

_EMAIL = re.compile(r"(?<![\w.+%-])[\w.+%-]+@[\w-]+(?:\.[\w-]+)+")
_SSN = re.compile(r"(?<!\w)[0-9]{3}-[0-9]{2}-[0-9]{4}(?!\w)")
# Require phone formatting so that unformatted series identifiers and quantities survive.
_PHONE = re.compile(
    r"(?<![\w+])(?:"
    r"(?:\+?1[ .-]?)?(?:\([2-9][0-9]{2}\)[ .-]?|[2-9][0-9]{2}[.-])[0-9]{3}[ .-][0-9]{4}"
    r"|(?:\+44[ -]?|0)(?:[127][0-9]{3}[ -][0-9]{6}|[12][0-9][ -][0-9]{4}[ -][0-9]{4}"
    r"|[12][0-9]{2}[ -][0-9]{3}[ -][0-9]{4})"
    r")(?!\w)"
)
_CARD = re.compile(r"(?<!\w)(?:[0-9]{4}(?:[ -][0-9]{4}){3}|[0-9]{13,19})(?!\w)")
_IPV4 = re.compile(r"(?<![\w.])(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?!\w|\.[0-9])")

# Only these fields are shown to the model. Source URLs and hashes stay local
# for snapshot lookups and citations.
EVIDENCE_FIELDS = ("title", "source_id", "release_family", "reference_period", "published_on", "retrieved_at", "paragraph_start",
                   "paragraph_end", "locator", "evidence_type", "table_title")


def has_instruction_override(text: str) -> bool:
    return _OVERRIDE.search(unicodedata.normalize("NFKC", text)) is not None


# What redact_pii puts in place of each kind of identifier; was_redacted reads them back.
EMAIL, SSN, PHONE, CARD, IP = REDACTION_MARKS = ("[EMAIL]", "[SSN]", "[PHONE]", "[CARD]", "[IP]")


def _mask_card(match):
    original = match.group()
    digits = [int(char) for char in original if char.isdigit()]
    total = sum(d if i % 2 == 0 else 2 * d - (9 if d >= 5 else 0)
                for i, d in enumerate(reversed(digits)))
    return CARD if total % 10 == 0 and len(set(digits)) > 1 else original


def _mask_ip(match):
    try:
        IPv4Address(match.group())
    except ValueError:
        return match.group()
    return IP


def was_redacted(text: str) -> bool:
    """Whether redacted text lost anything to redact_pii. Read from its marks, since the original is not kept; a
    visitor who types a mark themselves reads as redacted, which only keeps their question off public lists."""
    return any(mark in text for mark in REDACTION_MARKS)


def redact_pii(text: str) -> str:
    """Mask common structured identifiers. Names and free-form addresses need separate review."""
    text = _EMAIL.sub(EMAIL, text)
    text = _SSN.sub(SSN, text)
    text = _PHONE.sub(PHONE, text)
    text = _CARD.sub(_mask_card, text)
    return _IPV4.sub(_mask_ip, text)


def redact_tool_values(value):
    """Redact string values in tool arguments, preserving the JSON structure."""
    if isinstance(value, str):
        return redact_pii(value)
    if isinstance(value, dict):
        return {key: redact_tool_values(item) for key, item in value.items()}
    if isinstance(value, list):
        return [redact_tool_values(item) for item in value]
    return value


def evidence_for_model(source: dict) -> dict | None:
    """Build a redacted evidence view without changing the archived passage."""
    view = {key: source[key] for key in EVIDENCE_FIELDS if key in source}
    if any(has_instruction_override(v) for v in view.values() if isinstance(v, str)):
        return None
    body = source["text"]
    if has_instruction_override(body):
        paragraphs = re.split(r"\n\s*\n", body)
        marker = "[passage omitted]"
        body = "\n\n".join(marker if has_instruction_override(p) else p for p in paragraphs)
        remainder = body.replace(marker, "")
        # A match across paragraphs cannot safely be attributed to just one of them.
        if not remainder.strip() or has_instruction_override(remainder):
            return None
    view["text"] = body
    return {k: redact_pii(v) if isinstance(v, str) else v for k, v in view.items()}
