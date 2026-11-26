"""Find filings by issuer and reporting period, then rank verified statement rows."""

import json
import re


def compact(name):
    return "".join(re.findall(r"[a-z0-9]+", name.casefold()))


def issuer_words(name):
    words = re.findall(r"[a-z0-9]+", re.sub(r"\([^)]*\)", " ", name.casefold()).replace("&", " and "))
    while words and words[-1] in {"inc", "incorporated", "corp", "corporation", "company", "co", "ltd",
                                  "limited", "holdings", "plc", "llc"}:
        words.pop()
    return " ".join(words).removeprefix("the ")


def resolve_filings(db, company, period, eligible, question=""):
    words = issuer_words(company)
    key = compact(words)
    if not key:
        return [], "Supply a company name."
    exact, prefixes, mentioned = [], [], []
    for row in db.execute("SELECT * FROM filings ORDER BY snapshot"):
        if eligible is not None and row["snapshot"] not in eligible:
            continue
        names = {issuer_words(row["company"]), issuer_words(row["registrant"]),
                 issuer_words(re.split(r"_\d{4}", row["name"])[0])} - {""}
        if any(key == compact(name) for name in names):
            exact.append(row)
        elif len(key) >= 3 and any(compact(name).startswith(key) or words.startswith(name + " ") for name in names):
            prefixes.append(row)
        if any(re.search(r"(?<!\w)" + re.escape(name) + r"(?!\w)", question, re.I) for name in names):
            mentioned.append(row)
    matches = exact or prefixes or mentioned
    if not matches:
        return [], "No filing matched that company under the active filters."
    if len({row["company"] for row in matches}) > 1:
        return [], "Several issuers matched. Search with the full company name."
    if period:
        preferred = [r for r in matches if r["period"] == period]
        if preferred:
            return preferred, ""
        return matches, f"No filing labeled {period}; check the periods in this issuer's available filings."
    return matches, ""


def statement_evidence(db, filings, items, statement, query="", *, limit=2, groups=None):
    selected = {r["snapshot"]: r for r in filings}
    found = {}
    missing = []
    duration = re.search(r"\b(three|six|nine|twelve) months?\b", query.casefold())
    period = duration[1] + " months" if duration else ""
    if not period and re.search(r"\bquarter|q[1-4]\b", query, re.I) and not re.search(r"year.to.date|\bytd\b", query, re.I):
        period = "three months"
    for item in items:
        words = [w for w in re.findall(r"[^\W_]+", item.casefold()) if w not in {"and", "the", "of", "in", "for", "to"}]
        if not words:
            continue
        # Quote tokens so a model-supplied label cannot introduce FTS operators.
        terms = " OR ".join(f'"{w}"' for w in words)
        phrase = " ".join(words)
        rows = db.execute("""SELECT snapshot, page, table_no, row_no, heading, units, text FROM statement_rows
              WHERE statement_rows MATCH ? AND snapshot IN (SELECT value FROM json_each(?))
                AND (? IS NULL OR kind=?)
              ORDER BY (lower(label)=?) DESC, (instr(lower(text),?)>0) DESC,
                       (instr(lower(heading),'parent')>0)=? DESC,
                       bm25(statement_rows, 8, 1, 0.1), page, table_no, row_no LIMIT ?""",
              (terms, json.dumps(list(selected)), statement, statement, phrase, period, bool(re.search(r"\bparent\b", query, re.I)), limit)).fetchall()
        if not rows:
            missing.append(item)
        refs = set()
        for sid, page, table, row, heading, units, text in rows:
            f = selected[sid]
            ref = f"P{sid}.page-{page}.1-t{table}r{row}"
            refs.add(ref)
            found[ref] = {"snapshot_id": sid, "source_id": "company_filings", "title": f["title"],
                          "canonical_url": f["url"], "content_hash": f["content_hash"], "retrieved_at": f["retrieved_at"],
                          "source_link": f"{f['url']}#page={page}", "evidence_type": "pdf_table", "pdf_page": page,
                          "locator": f"PDF p. {page}, detected table {table}, row {row}",
                          "text": "\n".join(part for part in (heading, units, text) if part)}
        if refs and groups is not None:
            groups.append(refs)
    return found, missing
