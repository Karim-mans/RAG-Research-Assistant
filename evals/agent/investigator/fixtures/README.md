# Investigator eval fixtures

- `runs.jsonl` contains eight saved runs. Two winter-heating runs searched only STEO editions. A third also searched EIA news but filtered out the relevant article by title. Four development runs declined to answer. The April 2025 US CPI run supplies the starting point for the seeded cases in [cases.py](../cases.py).
- `triggers.json` records what prompted each real investigation, including user feedback, failed metrics and refusals.
- `passages.json`: seven CPI passages from the passage corpus, screened with `evidence_for_model` exactly as the agent shows them. The seeded cases use them as wrong-publisher evidence and as ranked-out candidates.

The investigator's `inspect_chunk` still reads today's archive (`data/eia.sqlite3`), so a rechunked archive can change what it sees there.
