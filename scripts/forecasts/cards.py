"""Prepare the Latest changes number cards from the checked, staged Explorer files."""
from decimal import Decimal
from hashlib import sha256
import json
from urllib.parse import urlencode

from .file_format import dump
from .files import tidy

MIN_PERCENT = 2
LABELS = {"mean": "average", "sum": "total", "december": "December level"}


def chart_line(edition, year):
    return {**{k: edition[k] for k in ("edition", "released_on", "file_name", "url", "sheet", "history_through")},
            "points": [v for v in edition["values"] if v["period"][:4] == year]}


def shown_cell(edition, period):
    point = next(v for v in edition["values"] if v["period"] == period)
    return {"released_on": edition["released_on"], "file_name": edition["file_name"], "sheet": edition["sheet"],
            "cell": point["cell"], "value": point["value"]}


def ranked_cards(folder, index):
    newest = index["newest_edition"]
    if not newest:
        return []
    years = {newest[:4], str(int(newest[:4]) + 1)}
    ranked = []
    for entry in index["series"]:
        data = json.loads((folder / entry["file"]).read_text(encoding="utf-8"))
        series = data["series"]
        editions = {e["edition"]: e for e in data["editions"]}
        rule = series["yearly_rule"]
        for change in data["yearly_changes"]:
            year = change["year"]
            if change["to_edition"] != newest or year not in years:
                continue
            # The yearly rows already require adjacent editions and complete years. Compare
            # the original cells as decimals before display rounding. Mean divisors cancel.
            previous = change["from_edition"]
            chart = [chart_line(editions[key], year) for key in (previous, newest)]
            old, new = [sum(Decimal(str(v["value"])) for v in line["points"]
                            if rule != "december" or v["period"].endswith("-12")) for line in chart]
            if not old or abs(new - old) * 100 <= MIN_PERCENT * abs(old):
                continue
            percent = (new - old) * 100 / abs(old)
            query = urlencode({"series": series["id"], "edition": newest, "overlays": previous,
                               "from": year, "to": year})
            direction = "up" if percent > 0 else "down"
            card = {**change, "series_id": series["id"], "unit": series["unit"], "yearly_rule": rule,
                    "released_on": editions[newest]["released_on"], "percent": tidy(percent),
                    "headline": f"{series['label']} {year} {LABELS[rule]} {direction} {abs(percent):.1f}%",
                    "chart": chart, "explorer": "/forecasts?" + query}
            # Bind the reference to the public figures and provenance, independent of the nightly badge.
            key = sha256(dump(card).encode()).hexdigest()
            # The investigation API takes one month. Select the largest contributing move,
            # with the earliest month breaking ties. Storage depends only on December.
            moves = [m for m in data["changes"] if m["to_edition"] == newest and m["from_edition"] == previous
                     and m["period"][:4] == year and (rule != "december" or m["period"].endswith("-12"))]
            move = min(moves, key=lambda m: (-abs(m["size"]), m["period"]), default=None)
            investigation = None if not move else {
                "series_id": series["id"], "target_period": move["period"], "kind": move["kind"],
                "from_edition": previous, "to_edition": newest,
                # The figures this card shows, so the API turns the request away if the archive now differs.
                "expected_cutoff": editions[newest]["released_on"],
                "expected_cells": [shown_cell(editions[key], move["period"]) for key in (previous, newest)],
            }
            ranked.append((abs(percent), {**card, "id": key, "explanation_ref": None, "investigation": investigation}))
    ranked.sort(key=lambda pair: (-pair[0], pair[1]["series_id"], pair[1]["year"]))
    return [card for _, card in ranked]


def write_cards(folder, current):
    """Run before the bundle digest. Only a previously activated index establishes a freshness baseline."""
    index = json.loads((folder / "index.json").read_text(encoding="utf-8"))
    cards = ranked_cards(folder, index)
    old_path = current / "index.json"
    if old_path.is_file():
        old = json.loads(old_path.read_text(encoding="utf-8"))
        known = {(e["edition"], e["released_on"]) for e in old["editions"]}
    else:
        known = None
    for card in cards:
        card["new_today"] = known is not None and (card["to_edition"], card["released_on"]) not in known
    payload = {"format": "steo-cards/1", "built_at": index["built_at"], "newest_edition": index["newest_edition"],
               "cards": cards}
    (folder / "cards.json").write_text(dump(payload), encoding="utf-8")
    return cards


def investigation_key(investigation):
    """Names one card's investigation: its monthly change, cutoff and both checked cells. The card's own ID covers the
    whole year's figures, so it can stay the same while the month to explain does not."""
    return sha256(dump(investigation).encode()).hexdigest()


def link_explanations(folder, saved):
    """Give each card the saved answer (by investigation_key) that explains its exact month; the others are left as
    they are. The file is replaced whole, so a failed write leaves the cards unlinked rather than broken."""
    path = folder / "cards.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    for card in payload["cards"]:
        if card["investigation"] and (ref := saved.get(investigation_key(card["investigation"]))):
            card["explanation_ref"] = ref
    partial = folder.parent / "cards.json.partial"  # outside the folder whose digest the bundle records
    try:
        partial.write_text(dump(payload), encoding="utf-8")
        partial.replace(path)
    finally:
        partial.unlink(missing_ok=True)
