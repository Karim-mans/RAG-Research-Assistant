"""The check of the news labels (scripts/sources/news_labels.py) against labels given by a person.

1. `sample` draws 50 real documents by a fixed rule and writes a sheet to fill in. What the rules say is kept apart.
2. Someone fills in the sheet's topics and regions without having seen the rules' labels.
3. `compare` saves the filled sheet, then says whether the rules pass.

The labels may be shown on the site (`SHOW_LABELS`) only after a pass. If they fail, the rules are corrected and checked
on a fresh sample. docs/evaluation.md has the commands.
"""
