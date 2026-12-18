# Energy and economics RAG benchmark

This first edition contains 80 questions about the November 2026 development archive. The questions cover inflation, monetary policy, fuel prices, electricity markets, and energy trade. The index used for the reference check is BM25 generation `e8e4f361d85142069ed59fd58ef810b0`. The archive includes releases through 19 November 2026.

| Split | Cases | With reference evidence from multiple documents | Answerable | Partial | Unanswerable |
| --- | ---: | ---: | ---: | ---: | ---: |
| Development | 40 | 26 | 34 | 3 | 3 |
| Validation | 20 | 14 | 17 | 2 | 1 |
| Release | 20 | 16 | 16 | 2 | 2 |

**Revision, 2026-12-03.** Ten development references were revised. Seven `synthesis` texts and one `limitation` were instructions to the judge rather than facts, so the judge treated things the questions never asked for as required: us-early-inflation, sep-oct-cpi-gap, fed-boe-september, fed-projections-promise, winter-outlook-update, solar-pipeline-risk and load-growth-horizons now state the answer as facts from their own evidence. Three references were tied to one source although another archived source gives an equally defensible answer: henry-hub-vintage-check also accepts the $3.53 2025 average in the Short-Term Energy Outlook tables from January 2026, gas-regional-exception also accepts the full-year 2025 Northwest Sumas decline, and dual-mandate-vs-uk's UK fact now matches the December 2025 Monetary Policy Summary, including its view of persistence and demand risks. Questions, evidence passages and quotes are unchanged. The wording of henry-hub-vintage-check was then simplified so that either reported figure ($3.52 or $3.53) reads as correct. Development scores from before this revision are not comparable with later ones.

Development includes the eight [original pilot questions](pilot.json) plus 32 [additions](development.json). The early-2026 US inflation question came from a real Studio session. The other 71 new prompts are AI-drafted. The references for all 72 additions were prepared using archived releases, independently of the agent’s answers. The new answer keys await human review. Their source excerpts have been checked against the local index. An excerpt locates a fact in a passage. The full passage and its metadata supply the surrounding evidence.

## How to use the splits

Use development to investigate failures. Choose between candidate configurations on [validation](validation.json). Reserve the [release split](release.json) for the final comparison after freezing prompts, retrieval, and judge settings. Related versions of a question belong in the same split. The offline audit checks for duplicate questions, reused IDs, evidence documents and named question families crossing splits. Different periods or topics can still exercise the same analytical skill. Count a document once even if several chunks support the answer.

The [visitor set](visitor.json) is separate from the three splits: about 30 questions written the way a visitor to the public site would ask them, for the publishing gate. Each is labelled `everyday`, `analyst` or `unanswerable` (outside what the publishers cover). None needs Bank of England documents, which the public site will not carry. The set has no reference answers; the answers are graded by hand. `load_cases("visitor")` loads it with empty facts. The audit and the existing evals take only the pilot and the three splits, so no command runs the set yet.

Run from the repository root. Both commands use the active local index and work offline.

```sh
uv run python -m evals.benchmarks
uv run python -m evals.benchmarks --split development --case winter-outlook-update
```

In the winter outlook example, the October report gives the initial comparison with last winter. The December report gives the revision and its drivers. A complete answer connects those baselines and distinguishes an updated forecast from an observed bill. For the six-release US inflation question, naming March as the exception is part of a complete answer.

## How the evaluators use the references

- Each evidence item pairs a required fact with a passage ID and an exact excerpt. The retrieval notebook measures coverage of these source facts. Other passages can earn credit under the usual grading rubric. A top-five ranking has a tight evidence budget for a six-release question.
- The DeepEval reference answer contains the source facts, the required analytical conclusion (`synthesis`) where applicable, and any evidence gap (`limitation`). G-Eval correctness receives that reference. Faithfulness uses the passages the agent actually saw. Only the question goes to the agent.
- A partial case needs the supported part of the answer and an explicit account of what cannot be established. An unanswerable case includes a reason and a source showing the boundary of the data. Many such questions explicitly restrict the evidence or the observation date. They run in the answer evaluation. Passage-ranking metrics require at least one positive target.
- Interpret context relevancy separately for abstentions. An agent can correctly decline even when it found little relevant context. An average DeepEval score does not establish that every requested part or citation is correct.

To evaluate the 40 development answers after reviewing the references, use the commands below. Collection and scoring call paid providers. Predictions and scores go in a split-specific directory.

```sh
uv run --group eval python -m evals.answer_quality.collect --split development
uv run --group eval python -m evals.answer_quality.score --run-dir data/answer-eval/development
uv run --group eval python -m evals.answer_quality.summary --run-dir data/answer-eval/development
```

## Adding and reviewing questions

1. Save naturally worded questions and failures from Studio when available. Keep their original wording and record the origin. For gaps in coverage, choose two or more archived documents that address different parts of the same problem.
2. Draft the question, one reference fact per piece of evidence, and the conclusion an analyst should draw. For a paid AI-assisted draft, the following command takes the October and December heating outlook passages and prints a JSON candidate. The `--source` values are passage refs, as answers and investigations show them; the summary line of a news passage is left out, as the agents leave it out. Each run sends the selected screened passages to the drafting model. Set `RAG_DRAFT_MODEL` or pass `--model` to change it.

   ```sh
   uv run python -m evals.benchmarks.draft --family winter-heating --source P33.1 --source P8.1
   ```

3. Read the full sources before accepting a draft. Check geography, dates, units, direction, and whether a figure was forecast or observed. For a comparison, try answering from just one release. If that covers the entire question, revise the question or classify it as a single-document case. Accept equivalent wording or evidence in the agent’s answer.
4. Verify a proposed gap against the named release, time cutoff, or archive inventory. A failed search alone cannot establish absence. Add the accepted case to the appropriate split file, keeping its family together. Record human sign-off in the case as `reviewed_by` and `reviewed_on`, then rerun the offline audit. Review all release cases before reporting a held-out score.

## Investigation cases

`investigations.json` holds 17 cases for "investigate this change": 10 revisions and 4 forecast errors of the
tracked STEO series, each with what EIA's reports said caused it, and 3 changes no report explains, where the
right answer is an evidence gap. Each case names the series, target period, both editions and their values, and
its cutoff: the newer edition's release date for a revision, the outcome's edition for a forecast error (the first
edition that recorded the month as history). The explanation is written only from passages published on or
before the cutoff, quoted in `evidence`. `misleading` lists passages before the cutoff that look relevant but do
not explain the change; `after_cutoff` lists later passages that would explain it, so using one is leakage.

Check the cases against the corpus and an archive whose forecast values table is built (read-only, no paid calls):
`uv run python -m evals.benchmarks.investigations --archive PATH`. Running and scoring investigations on them is paid:
see [Evaluate investigations of forecast changes](../../docs/evaluation.md#evaluate-investigations-of-forecast-changes).
