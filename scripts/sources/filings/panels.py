"""Cross-check PDF tables that print repeating year columns under multiple group headings."""

import re


YEARS = re.compile(r"\b((?:19|20)\d\d)\s+((?:19|20)\d\d)\s+(Change)\b", re.I)
VALUE = re.compile(r"(?<![\w.])(?:[$€£]\s*)?(?:\([−-]?\d[\d,]*(?:\.\d+)?\)|[−+-]?\d[\d,]*(?:\.\d+)?|NM|N/M|—|–)(?:\s*%)?(?![\w.])")


def check_single_rows(lines, table):
    """Drop values assigned to a printed section heading or to an empty currency cell."""
    standalone = {line.casefold() for line in lines if line.endswith(":")}
    rows = []
    for row in table["rows"]:
        parts = row["text"].split(" | ")
        cells = [i for i, part in enumerate(parts) if " / " in part]
        if cells and cells[0] and parts[cells[0] - 1].casefold() in standalone:
            continue
        if any(re.fullmatch(r"[\s$€£]+", parts[i].rsplit(" / ", 1)[-1]) for i in cells):
            continue
        rows.append(row)
    return {**table, "rows": rows}


def aligned_panels(page, table):
    lines = [line.strip() for line in page.splitlines() if line.strip()]
    headers = []
    for i, line in enumerate(lines):
        groups = list(YEARS.finditer(line))
        if i and len(groups) > 1:
            headers.append((i, groups))
    if not headers:
        return check_single_rows(lines, table)

    # A parser can retain a previous panel's group names or shift columns at a footnote.
    # Use only names also found consecutively in the printed heading above this panel.
    names = {name.strip() for row in table["rows"] for cell in row["text"].split(" | ")
             for name in cell.split(" / ")[:-1] if len(name) < 120 and re.search(r"[a-z]", name, re.I)}
    choices = "|".join(re.escape(n) for n in sorted(names, key=lambda s: (-len(s), s)))
    rows, notes = [], []
    for panel, (i, groups) in enumerate(headers, 1):
        bands = [g.groups() for g in groups]
        column_names = r"\s+".join([f"({choices})"] * len(groups))
        match = re.search(r"(?<!\w)" + column_names + r"$", lines[i - 1], re.I) if choices else None
        columns = " ".join(g[0] for g in groups)
        if not match or not lines[i].endswith(columns) or len(set(bands)) != 1:
            notes.append(f"Could not verify the printed group headers in panel {panel}.")
            continue
        period = lines[i - 1][:match.start()].strip(" ,")
        headings = [f"{group} / {year}" for group, band in zip(match.groups(), bands) for year in band]
        end = headers[panel][0] - 1 if panel < len(headers) else len(lines)
        for line_no in range(i + 1, end):
            line = re.sub(r"\([a-z]\)", "", lines[line_no])
            values = list(VALUE.finditer(line))
            if len(values) != len(headings):
                continue
            label = line[:values[0].start()].strip()
            if not re.search("[a-z]", label, re.I) or VALUE.sub("", line[values[0].start():]).strip():
                continue
            cells = [f"{h} / {v[0]}" for h, v in zip(headings, values)]
            rows.append({"table": panel, "row": line_no + 1, "text": " | ".join(filter(None, [period, label, *cells]))})
    if not rows:
        notes.append("No rows could be aligned to the printed group and year headings.")
    return {"rows": rows, "notes": notes}
