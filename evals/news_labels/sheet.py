"""The sheet a person fills in, as JSON and as CSV with the same content, and reading it back.

It holds nothing of the rules' labels: no groups, no counts, and the items in an order of chance.
"""

import csv
import hashlib
import json

from scripts.sources.news_labels import REGIONS, TOPICS

FORMAT = "news-label-sheet/1"
FIELDS = ("number", "publisher", "title", "published_on", "extract", "link")
EXPLANATION = [
    ["What to do", "Give each item its topics and one region, by what it is mainly about. A passing mention does not count."],
    ["Extract", "The publisher's own opening words. It is empty where only the title counts. Open the link if you need more."],
    ["topics", "One, several or none of: oil, gas, electricity, renewables. Write none when there is none."],
    ["oil", "Crude oil and what is made or sold with it: petrol, diesel, jet fuel, heating oil, propane."],
    ["gas", "Natural gas, piped or liquefied."],
    ["electricity", "Making, moving, storing, using or pricing electricity: generation, the grid, batteries, power prices, "
                    "nuclear power, coal- and gas-fired power. Not wind, sun, water or other renewable sources: see "
                    "renewables."],
    ["renewables", "Wind, sun, water and other renewable sources, biofuels, and Great British Energy (the UK's publicly "
                   "owned clean power company; its nuclear arm, Great British Energy – Nuclear, is electricity). An item about a "
                   "renewable source is renewables, and also electricity only when it names nuclear power, coal-, gas- or "
                   "oil-fired power, the grid or transmission lines: \"Nuclear and hydropower output rose\" is both, "
                   "\"Solar generation passed coal\" renewables only."],
    ["none", "Everything else: energy in general with no source named (bills, clean energy, energy security), coal mining, "
             "hydrogen, nuclear fusion, electric and hybrid cars and their sales, carbon capture, inflation, interest rates."],
    ["Short-Term Energy Outlook", "EIA's monthly forecasts. Every edition and its data tables have chapters on oil, natural "
                                  "gas, electricity, renewables and coal."],
    ["Energy price cap", "Ofgem's limit on what suppliers may charge households for gas and electricity."],
    ["region", "One of: us, uk, global."],
    ["us or uk", "Mainly about that country, its trade and agreements with others included."],
    ["global", "Mainly about another country, several countries or the world."],
]


class SheetError(ValueError):
    """The filled sheet cannot be compared."""


def build(chosen):
    items = [{"number": number, **{name: item[name] for name in FIELDS[1:]}, "topics": None, "region": None}
             for number, item in enumerate(chosen, 1)]
    return {"format": FORMAT, "sample": fingerprint(items), "explanation": EXPLANATION, "items": items}


def fingerprint(items):
    """What names a sample: its items as they are shown."""
    shown = [[item[name] for name in FIELDS] for item in items]
    return hashlib.sha256(json.dumps(shown, ensure_ascii=False).encode()).hexdigest()[:16]


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def write_csv(path, sheet):
    # With a byte order mark, without which Excel garbles pound signs and quotes.
    with open(path, "w", encoding="utf-8-sig", newline="") as file:
        rows = csv.writer(file)
        rows.writerow(["sample", sheet["sample"]])
        rows.writerows(sheet["explanation"])
        rows.writerow([*FIELDS, "topics", "region"])
        rows.writerows([item[name] for name in FIELDS] + ["", ""] for item in sheet["items"])


def read_filled(path, sheet):
    """[{"number", "topics", "region"}] from a filled copy of the sheet, JSON or CSV. SheetError says everything that is
    missing or not of this sample."""
    sample, rows = (_csv if path.suffix.lower() == ".csv" else _json)(path)
    if sample != sheet["sample"]:
        raise SheetError(f"{path} is a sheet of another sample ({sample}, not {sheet['sample']}).")
    problems, labelled = [], []
    given = {str(row.get("number")): row for row in rows}
    if len(given) < len(rows) or set(given) - {str(item["number"]) for item in sheet["items"]}:
        problems.append("it has rows that are twice there or not of the sample")
    for item in sheet["items"]:
        row = given.get(str(item["number"]), {})
        topics, region = _topics(row.get("topics")), str(row.get("region") or "").strip().lower()
        problems += [f"number {item['number']} {problem}" for problem in _row_problems(item, row, topics, region)]
        labelled.append({"number": item["number"], "topics": [t for t in TOPICS if t in (topics or ())], "region": region})
    if problems:
        raise SheetError(f"{path} cannot be compared: " + "; ".join(problems) + ".")
    return labelled


def _row_problems(item, row, topics, region):
    if not row:
        return ["is missing"]
    problems = []
    if (row.get("title"), row.get("link")) != (item["title"], item["link"]):
        problems.append("is another item than in the sample")
    if topics is None:
        problems.append("has no topics (write none if it has none)")
    elif not set(topics) <= set(TOPICS):
        problems.append(f"has topics other than {', '.join(TOPICS)} or none: {row['topics']}")
    if not region:
        problems.append("has no region")
    elif region not in REGIONS:
        problems.append(f"has a region other than {', '.join(REGIONS)}: {region}")
    return problems


def _topics(value):
    """The topics written down, [] for none, or None when the place was left empty."""
    words = value if isinstance(value, list) else str(value or "").replace(";", ",").split(",")
    words = [str(word).strip().lower() for word in words if str(word).strip()]
    if not words and not isinstance(value, list):
        return None
    return [] if words == ["none"] else words


def _json(path):
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise SheetError(f"{path} is not a label sheet.")
    return data.get("sample"), data["items"]


def _csv(path):
    try:
        with open(path, encoding="utf-8-sig", newline="") as file:
            rows = [row for row in csv.reader(file) if any(row)]
    except UnicodeDecodeError:
        raise SheetError(f"{path} is not in UTF-8. Save it again as \"CSV UTF-8\".") from None
    start = next((n for n, row in enumerate(rows) if row[0] == "number"), None)
    if start is None or rows[0][0] != "sample":
        raise SheetError(f"{path} is not a label sheet.")
    return rows[0][1], [dict(zip(rows[start], row)) for row in rows[start + 1:]]
