# Investigator eval fixtures

- `runs.jsonl`: four live research-agent runs copied unchanged from `data/answer-eval/live/` on 2026-11-27. Three answer the winter heating question and failed review: every search went to STEO editions instead of the EIA news articles that carry the Winter Fuels Outlook. The fourth, US CPI for April 2025, is correct, and the seeded cases in `../cases.py` break copies of it.
- `triggers.json`: the trigger each winter run was investigated with: the saved investigation's trigger or, for the retry, the metric trigger built from its scores.
- `passages.json`: seven CPI passages from the passage corpus, screened with `evidence_for_model` exactly as the agent shows them. The seeded cases use them as wrong-publisher evidence and as ranked-out candidates.

The investigator's `inspect_chunk` still reads today's archive (`data/eia.sqlite3`), so a rechunked archive can change what it sees there.
