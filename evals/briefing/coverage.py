"""Which entries each coverage figure is counted over."""


def coverage_groups(days, nightly):
    """The required entries, named by day and id, in three groups that are always reported together.

    overall     everything a briefing of the day should have covered, whatever the source
    archive     what the historical archive held
    production  what the sources in `nightly`, the live collection, would have held
    """
    entries = [(f"{day['cutoff']} {item['id']}", item["evidence"])
               for day in days for item in day["items"] if item["required"]]
    return {"overall": [name for name, _ in entries],
            "archive": [name for name, evidence in entries if evidence["held"]],
            "production": [name for name, evidence in entries if evidence["held"] and evidence["source"] in nightly]}
