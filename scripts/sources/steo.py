"""Readable titles for EIA's Short-Term Energy Outlook files, which the archive names after the file itself."""

import re

from .cpi import MONTHS

FILE = re.compile(r"([a-z]{3})(\d{2})(_base\.xlsx|\.pdf)")
NOTICE = re.compile(r"notice_data_(\d{2})_(\d{2})_(\d{4})\.php")


def notice_day(address):
    """The day a data notice's file name gives (YYYY-MM-DD), or None for a name without one."""
    match = NOTICE.search(address)
    return f"{match[3]}-{match[1]}-{match[2]}" if match else None


def readable_title(source, title):
    """The edition a file name stands for ("nov26.pdf"); any other title as it is."""
    if source != "eia_steo":
        return title
    if match := FILE.fullmatch(title):
        month = next((month for month in MONTHS if month.lower().startswith(match[1])), None)
        if month:
            return f"Short-Term Energy Outlook, {month} 20{match[2]}" + (" (data tables)" if match[3] != ".pdf" else "")
    if match := NOTICE.fullmatch(title):
        return f"Short-Term Energy Outlook, data notice of {int(match[2])} {MONTHS[int(match[1]) - 1]} {match[3]}"
    return title
