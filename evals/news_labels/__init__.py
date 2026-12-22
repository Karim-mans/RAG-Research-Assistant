"""The check of the news labels (scripts/sources/news_labels.py) against labels given by a person.

1. `sample` draws 50 real documents by a fixed rule and writes a sheet to fill in. What the rules say is kept apart.
2. Someone fills in the sheet's topics and regions without having seen the rules' labels.
3. `compare` saves the filled sheet, then says whether the rules pass.

After a failure the rules are corrected and checked on a fresh sample: 50 items again, or, for the first check's agreed
fixes to electricity and renewables, a recheck of 20 fresh items that name them (`sample --recheck`). Both checks failed as
measured. Karim accepted the corrected rules as v1 on 2026-12-22, so the labels are on the site (`SHOW_LABELS`) and the
rules are frozen. docs/evaluation.md has the commands and the results.
"""
