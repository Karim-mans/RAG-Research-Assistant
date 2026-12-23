"""Prepare the day's document cards from the checked public catalog, independently of STEO."""
from collections import defaultdict
from datetime import timedelta
import json
from urllib.parse import urlsplit

from scripts.indexing.summaries import split_summary
from scripts.retrieval.keyword import open_catalog
from scripts.sources.registry import REGISTRY, briefing_outlets, public_publishers, sources

# A night that catches up on a news outlet brings weeks of reports, and an older one is no news.
OUTLET_REPORTS_WITHIN = timedelta(days=7)


def public_link(url):
    try:
        link = urlsplit(url)
        return link.scheme in ("http", "https") and link.hostname and link.username is None
    except ValueError:
        return False


def document_cards(db, day, registry=REGISTRY, *, since=None):
    """Read one heading per snapshot collected after `since`, the end of the last run that served its index, so
    arrivals of a failed night or a Mac check-in still show; before the first such run, those collected on `day`."""
    permitted, outlets = public_publishers(registry), briefing_outlets(registry)
    oldest_report = (day - OUTLET_REPORTS_WITHIN).isoformat()
    grouped = defaultdict(dict)
    # by_snapshot indexes snapshot_id in passage order. Don't scan every workbook row or return whole documents.
    rows = db.execute("""
        SELECT r.source_id, r.published_on, p.metadata, p.text
        FROM releases r JOIN passages p ON p.position = (
            SELECT min(position) FROM passages WHERE snapshot_id = r.snapshot_id
        )
        WHERE CASE WHEN :since IS NULL THEN date(p.metadata ->> '$.retrieved_at') = :day
                   ELSE julianday(p.metadata ->> '$.retrieved_at') > julianday(:since) END
        ORDER BY r.snapshot_id
    """, {"since": since.isoformat() if since else None, "day": day.isoformat()})
    for source, published, metadata, text in rows:
        if source not in permitted or source in outlets and (published or "") < oldest_report:
            continue
        meta = json.loads(metadata)
        url = meta.get("canonical_url")
        if not url or not public_link(url) or not meta.get("title"):
            continue
        # Higher snapshot IDs supersede earlier versions of the same publisher document.
        grouped[source][meta["document_id"]] = {
            "title": meta["title"], "url": url, "published_on": published,
            "summary": split_summary(text)[1] if source == "eia_news" else None,
        }
    publishers = []
    for entry in sources(registry):
        docs = grouped.get(entry["id"])
        if docs:
            publishers.append({**{k: entry[k] for k in ("id", "publisher", "credit", "licence")},
                               "documents": sorted(docs.values(), key=lambda d: (d["title"], d["url"]))})
    return {"format": "new-documents/1", "collected_on": day.isoformat(), "publishers": publishers}


def write_documents(index, folder, day, registry, *, since=None):
    with open_catalog(index.keywords) as (_, db):
        data = document_cards(db, day, registry, since=since)
    folder.mkdir(exist_ok=True)
    (folder / "documents.json").write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n",
                                           encoding="utf-8")
    return sum(len(group["documents"]) for group in data["publishers"])
