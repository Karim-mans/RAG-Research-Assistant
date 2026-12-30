"""Build the Explorer files from the archive and the checked public search index, before activation."""

from contextlib import closing
from datetime import datetime, UTC
import json
import shutil
import sqlite3

import tiktoken

from scripts.daily.spend import MeteredEmbeddings
from scripts.economy import inflation, rates
from scripts.forecasters import entered
from scripts.forecasters.file_format import FILE as FORECASTERS
from scripts.forecasters.files import write_forecasters
from scripts.forecasts import SERIES, build_forecast_values, passages
from scripts.forecasts.cards import write_cards
from scripts.forecasts.file_format import dump
from scripts.forecasts.files import write_files
from scripts.indexing.embeddings import MODEL, article_embedder
from scripts.retrieval.keyword import open_catalog
from scripts.retrieval.rerank import RERANK_MODEL, rerank_passages, usd_per_search
from scripts.sources.registry import check_server_source


def metered_search(steps, index):
    """Use the existing public collection. Charge the query and each actual rerank before sending."""
    meter = MeteredEmbeddings(steps.budget, MODEL, tiktoken.encoding_for_model(MODEL))

    def rerank(*args, **kwargs):
        # F7 limits the request to forty documents, within a single search unit.
        steps.budget.reserve_search(RERANK_MODEL, usd_per_search())
        return rerank_passages(*args, **kwargs)

    collection = steps.chroma().get_collection(index.collection, embedding_function=steps.embedder or article_embedder())
    search = passages.ReportSearch(index.keywords, collection, reranker=rerank)

    def find(series, snapshots):
        meter([passages.query(series)])
        return search(series, snapshots)

    return find


def usable(saved, reports):
    """The saved searches of these editions. One of a series on hold that no longer fits its report is left out, since
    it is not searched again here: the series shows what the command found for it, or nothing."""
    on_hold = [series for series in SERIES if series.searches_on_hold]
    outdated = {passages.key(edition, series) for edition, series in passages.to_search(saved, reports, on_hold)}
    return {k: e for k, e in saved.get("entries", {}).items() if e["edition"] in reports and k not in outdated}


def build(steps, out):
    archive = steps.paths.archive
    index = steps.built()
    cache_path = archive.parent / "forecast-passages.json"
    with closing(sqlite3.connect(archive)) as db:
        result = build_forecast_values(db)
        editions = result["editions"]
        if not editions:
            if (steps.served_files / "index.json").exists():
                raise ValueError("No STEO workbooks remain in the archive")
            return {"editions": 0, "rows": 0, "searches": 0}
        check_server_source(passages.PUBLISHER, steps.registry)
        with open_catalog(index.keywords) as (_, catalog):
            reports = passages.edition_reports(catalog, editions)
        saved = passages.read_cache(cache_path)
        cache = passages.cached(usable(saved, reports))
        searched = [series for series in SERIES if not series.searches_on_hold]
        count = passages.estimate(passages.to_search(cache, reports, searched), reports)["searches"]
        search = metered_search(steps, index) if count else None
        cache = passages.find_passages(cache, reports, search, searched, save=lambda done: passages.write_cache(cache_path, done))
        passages.write_cache(cache_path, cache)
        with open_catalog(index.keywords) as (_, catalog):
            texts = passages.report_texts(catalog, cache)
        write_files(db, out, built_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    passages=passages.edition_passages(cache), reports=passages.report_links(cache), texts=texts)
        write_cards(out, steps.served_files)
        return {"editions": len(editions), "rows": result["rows"], "missing": result["missing"], "searches": count}


# The Economy pages, by section name (scripts/daily/sections.py): their title, file and writer.
ECONOMY_PAGES = {"inflation": ("Inflation", inflation.FILE, inflation.write_inflation),
                 "rates": ("Interest rates", rates.FILE, rates.write_rates)}


def served_parts(path):
    """The content of an Economy page's file being served, or None when there is none or it cannot be read. It is only
    a fallback, so a damaged one must not stop the next from being built."""
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
        return content if all(isinstance(part["country"], str) for part in content["parts"]) else None
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None


def build_economy(steps, out, section):
    """Stage an Economy page's file, whatever became of the Explorer's. A country that cannot be built keeps the part
    being served, and the whole file is kept if the archive cannot be read; returns what went wrong, or None."""
    title, name, write = ECONOMY_PAGES[section]
    out.mkdir(exist_ok=True)
    path = steps.served_files / name
    served = served_parts(path)
    try:
        with closing(sqlite3.connect(steps.paths.archive)) as db:
            problems = write(db, out, served)
    except Exception as error:
        if served:
            shutil.copyfile(path, out / name)
        problems = [f"{type(error).__name__}: {error}"]
    return f"{title} page not rebuilt, what is served is kept: {'; '.join(problems)}" if problems else None


LEFT_OUT = "Compare forecasters published without the figures entered by hand"


def build_forecasters(steps, out):
    """Stage the Compare forecasters view's file, whatever became of the Explorer's. The one being served is kept if it
    cannot be built. Returns why it was kept or none built, and what was left out of the staged file, each or None."""
    out.mkdir(exist_ok=True)
    served = steps.served_files / FORECASTERS
    figures, left_out = entered_figures()
    try:
        with closing(sqlite3.connect(steps.paths.archive)) as db:
            written, left_out = _write_forecasters(db, out, figures, left_out)
            if written and (_from_archive(out / FORECASTERS) or not _from_archive(served)) or not served.is_file():
                return None, left_out
        raise ValueError("the archive no longer holds any forecaster's figures")
    except Exception as error:
        kept = served.is_file()
        if kept:
            shutil.copyfile(served, out / FORECASTERS)
        return (f"Compare forecasters {'not rebuilt, what is served is kept' if kept else 'not built'}: "
                f"{type(error).__name__}: {error}"), left_out


def entered_figures():
    """The figures entered by hand (scripts/forecasters/entered.json), and what went wrong with them or None. A fault
    anywhere in the file leaves every one of them out, so no wrong number is published and the other forecasters are."""
    try:
        return entered.figures(entered.FILE), None
    except Exception as error:
        return [], f"{LEFT_OUT}: {type(error).__name__}: {error}"


def _write_forecasters(db, out, figures, left_out):
    """Write the file with the figures entered by hand or, if it cannot be with them but can without, without them.
    Returns whether it was written and what was left out."""
    try:
        return write_forecasters(db, out, figures), left_out
    except ValueError as error:
        if not figures or not write_forecasters(db, out, ()):  # raises the archive's own fault, if it has one
            raise
        return True, f"{LEFT_OUT}: {type(error).__name__}: {error}"


def _from_archive(path):
    """Whether a file holds a forecaster the archive gave, not only those entered by hand. One that cannot be read may."""
    try:
        lines = [each for price in json.loads(path.read_text(encoding="utf-8"))["prices"] for each in price["forecasters"]]
        return any(each["series_id"] not in entered.BY_HAND for each in lines)
    except (OSError, ValueError, LookupError, TypeError):
        return True


def keep_previous(current, out):
    """Stage the served bundle's Explorer files again when tonight's cannot be built, so the index still switches
    and the Explorer keeps what it showed. Its number cards are no longer new today. Returns the files kept."""
    served = current / "forecasts"
    if not (served / "index.json").is_file():
        return 0
    out.mkdir()
    kept = 0
    for path in served.iterdir():
        if path.name == "documents.json" or path.is_symlink() or not path.is_file():
            continue  # tonight's document list is written afresh
        shutil.copyfile(path, out / path.name)
        kept += 1
    cards = out / "cards.json"
    if cards.is_file():
        payload = json.loads(cards.read_text(encoding="utf-8"))
        for card in payload.get("cards", []):
            card["new_today"] = False
        cards.write_text(dump(payload), encoding="utf-8")
    return kept
