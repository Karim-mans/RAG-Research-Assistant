"""The check of the news labels (scripts/sources/news_labels.py) against labels given by a person.

1. `sample` draws 50 real documents by a fixed rule and writes a sheet to fill in. What the rules say is kept apart.
2. Someone fills in the sheet's topics and regions without having seen the rules' labels.
3. `compare` saves the filled sheet, then says whether the rules pass.

The first check (50 items) failed. So did a recheck of 20 fresh items that name what its agreed fixes to electricity and
renewables are about (`sample --recheck`). Karim accepted the corrected rules as v1 on 2026-12-22, so the labels are on
the site (`SHOW_LABELS`) and the rules are frozen. docs/evaluation.md has the commands and the results.
"""
