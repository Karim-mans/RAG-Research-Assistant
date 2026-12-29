# Evaluation

How the retrieval, answers, agent actions, investigator and whole assistant are evaluated, and how to rerun each evaluation. The latest results are in the [README](../README.md#evaluation) and the [scorecard](evaluation-results.json).

## Evaluate retrieval

Open the [retrieval evaluation notebook](../notebooks/retrieval_eval.ipynb) and select the project’s `.venv` as the Python kernel. The default uv setup includes ipykernel and pandas. It starts with one case from the [eight-question pilot](../evals/benchmarks/pilot.json). Set `split = "development"` in the notebook for the expanded development questions. The reference passage IDs refer to specific snapshots in the development archive. The notebook checks those IDs against your local index before collection. A small fresh archive is enough to try search, but matching snapshots are required to reproduce the benchmark.

The notebook compares BM25, dense search, RRF, and RRF followed by Cohere reranking. It reports nDCG@5, Hit@5, MRR@5, capped recall@5 and coverage of the required facts. Capped recall@5 divides the supporting passages in the top five by five or by the number of supporting passages in the judged pool, whichever is smaller, because repeated releases give most questions more than five. You can grade the pooled passages by hand or enable the OpenAI relevance judge and check its agreement with human grades. Human grades take precedence. Fresh ranking collection uses OpenAI and Cohere credentials. The search and judge switches both default to off. Rankings and judgments are saved under `data/retrieval-eval/`.

The research agent splits a comparison into one search per publisher and per month, so the notebook also runs each development question's planned searches ([searches.py](../evals/benchmarks/searches.py), written from the question alone and shared with the research agent's goldens) through the agent's own search code. A comparison whose parts sit in different documents of one publisher, such as two meetings or two articles, gets one search per part with its own focused query. As in the agent, a question with more than one planned search ranks each part on its own focus, and one with a single planned search ranks it on the whole question plus its focus. Months requested from a publisher whose editions carry no month tags are dropped with a note, saved with each search's results alongside the months that have no edition. It scores the passages they return together, against Cohere's ranking of the single unfiltered search cut at the same number of passages. That single search ranks the same screened text the agent's search sends to Cohere. Grades from an earlier run can be reused with `REUSE_GRADES_FROM`, so only newly surfaced passages need the judge. For a run on another index generation, also set `REUSE_CATALOG` to that generation's `passages.sqlite3`: a grade carries over only when the passage's text below its heading is unchanged.

## Evaluate answers with DeepEval

The [80-question benchmark](../evals/benchmarks/README.md) includes trend analysis, cross-document synthesis, and partial or missing evidence. Run `uv run python -m evals.benchmarks` to check the references offline. The commands below collect and score the eight original pilot questions.

```sh
uv run --group eval python -m evals.answer_quality.collect
uv run --group eval python -m evals.answer_quality.score
uv run --group eval python -m evals.answer_quality.summary
```

To collect a larger split, pass `--split development` or `--split validation` to collection. Pass the matching `--run-dir data/answer-eval/development` or `--run-dir data/answer-eval/validation` to scoring and summary. Reserve `--split release` until the configuration is frozen.

Collection calls the normal research agent once per question. It saves the answer, its cited answer (`cited`: claims with their refs and quotes, the evidence gap and the sources; null when nothing was verified), LangSmith run ID, expected facts, and screened passages actually delivered by search and read (plus any table passage a citation was moved to, marked `"shown_to_model": false`) under `data/answer-eval/answers.jsonl`. For your own cases, pass `--dataset path/to/cases.jsonl` to collection with one object per line containing `question`, `expected_answer`, and an optional unique `id`. Use the same `--run-dir` on each command to keep a separate experiment.

Scoring reuses saved answers and calls the OpenAI judge for answer relevancy, faithfulness, contextual relevancy, and G-Eval correctness. Correctness reads the question as well as the answer and the reference: it requires what the question asks for, treats other reference details such as attributions or vote tallies as optional, keeps an answer that misses or hedges a required part below the pass mark, and scores a refusal low when the reference has the facts. Each score records its rubric (`correctness-v3`); a resumed run refuses scores from an earlier rubric. The judge defaults to `gpt-6-luna`. Set `RAG_EVAL_MODEL` or pass `--model` to select another judge. Full runs write scores and reasons to `scores.jsonl`. The summary writes `experiment.jsonl` and uses the original 0.7 pass threshold. Use `--sequential` for the original one-at-a-time scoring flow. To inspect one metric with its reason and pass status, run:

```sh
uv run --group eval python -m evals.answer_quality.score --case uk-inflation --metric faithfulness
```

The other metric names are `answer_relevancy`, `context_relevancy`, and `correctness`. Individual checks print their results and preserve the full scorecard.

## Run a benchmark and view the results

Open the saved eight-question pilot in a browser with these macOS commands. Generating the HTML report reads local scores and requires no API calls. Expand a question to compare the agent answer, reference, evidence and judge reasons, or filter to questions with a failed metric.

```sh
uv run python -m evals.answer_quality.report
open data/answer-eval/report.html
```

Run the complete unit suite, audit all 80 reference cases and exercise the four CPI edition-retrieval checks offline:

```sh
uv run python -m unittest discover -s tests -t .
uv run python -m evals.benchmarks
uv run python -m evals.benchmarks.cpi_coverage
```

For a paid end-to-end answer evaluation, choose one command below. Each creates a separate experiment under `data/answer-eval/runs/`, collects model answers, scores all four DeepEval metrics, prints a summary, and writes a browser report. The terminal prints its path. The live agent and answer evaluations use Cohere after candidate retrieval. Passage search collects up to 50 hits per branch, fuses up to 40, and returns the top five after reranking, at most two from one document unless the search names months. The first search can list up to three parts, each searched and reranked on its own query. With reference months, each month's editions are searched separately and keep their best passage after reranking, plus the opening passage of that edition. Exact citation reads and workbook coordinates use their specified locations directly. Run summaries record rerank calls, latency and any search units reported by Cohere.

```sh
uv run --group eval python -m evals.answer_quality --split development
```

## Evaluate the agent's actions

The answer evaluation scores what the agent says. The [research agent evaluation](../evals/agent/research/) scores what it does: which tools it chose, with which arguments, and how many steps it took. It runs the agent once on each of 11 development questions in [the goldens](../evals/agent/research/dataset.py), which list the searches a well-behaved agent makes. DeepEval records each run while the agent works, and seven metrics score it.

| Metric | What it checks | Judge |
| --- | --- | --- |
| Tool correctness | The expected searches were made: publisher and reference months, compared exactly | No |
| Argument correctness | The search queries and other arguments suit the question; each call carries a description of what its parameters do | Yes |
| Step efficiency | The run reached its answer without unnecessary steps | Yes |
| Agent loop detection | No repeated identical calls or near-identical consecutive decisions | No |
| Reworded repeats | No two searches with the same publisher and editions whose query words mostly overlap | No |
| Task completion | The final answer does what the question asked, judged from the question, the steps and that answer | Yes |
| Answer correctness | The answer agrees with the reference, using the answer evaluation's rubric | Yes |

```sh
uv run --group eval python -m evals.agent.research
uv run --group eval python -m evals.agent.research --metric step_efficiency
```

Each run calls OpenAI and Cohere for the 11 answers, plus the judge for four of the metrics. Step efficiency and task completion read the whole run, so they cost more per question than the answer metrics. Results, including each run's tool calls and the judge's reasons, are saved to `data/agent-eval/<timestamp>/results.jsonl`. DeepEval keeps the recorded runs on this machine unless a Confident AI API key is configured. Set `DEEPEVAL_TELEMETRY_OPT_OUT=1` in `.env` to stop its usage telemetry. A Cohere trial key allows 10 calls a minute, so runs start 31 seconds apart; pass `--pace 0` with a production key.

## Evaluate the investigator

The [investigator evaluation](../evals/agent/investigator/) checks whether the investigator finds the known cause of a failed answer. Its 13 [goldens](../evals/agent/investigator/cases.py) are saved runs with a labelled cause, built the two ways failure-attribution benchmarks use: 7 real failures and 6 copies of a correct run broken on purpose. The real ones are 3 winter-heating answers (two searched only STEO editions and one also searched EIA news with a title filter that returned nothing) and 4 refusals from the development run, investigated as live review would, with no reference answer. The seeded ones are a judge error, a misstated figure, a search of the wrong publisher, evidence ranked below the cut-off, a justified refusal (BLS never published October 2025 CPI) and one left intact.

Besides reading the saved run, the investigator has two local, read-only lookups for telling whether evidence exists: `browse_catalog` lists archived titles, publishers, dates and editions, and `search_archive` is a keyword search across the whole archive that ignores the agent's filters. Both run on the keyword index with no API calls, return titles and short snippets rather than answers, and are capped at 3 per investigation.

| Metric | What it checks | Judge |
| --- | --- | --- |
| Stage | The diagnosed stage matches the label (some goldens accept a second stage) | No |
| Decisive evidence | The explanation names the ref, search or publisher that shows the fault | No |
| Grounded | Every ref, search ID and call ID it mentions came from its prompt or a tool result | No |
| Retry hint | Retrieval and citation diagnoses give a hint that leaks no expected figure or reference wording; other stages give none | No |
| Diagnosis correctness | The explanation describes the same cause as the label | Yes |
| Step efficiency | It reached its diagnosis without unnecessary tool calls | Yes |
| Agent loop detection | No repeated identical calls | No |

```sh
uv run --group eval python -m evals.agent.investigator
uv run --group eval python -m evals.agent.investigator --case seed-reranked-out
```

The goldens are fixed files, so a run makes no searches or Cohere calls: it pays only for the investigator's model calls and two judge metrics. Results are saved to `data/agent-eval/investigator/<timestamp>/results.jsonl`.

## Evaluate the whole assistant

The [paired evaluation](../evals/assistant/) runs each benchmark question through the full `rag_assistant` graph as a user would: research, review, then investigation and one retry when review flags the answer. Like a real user question it carries no reference answer, so live review can only check faithfulness and whether the agent answered at all. Afterwards the benchmark reference grades the first and the final answer with the correctness rubric. When the first score falls between 0.6 and 0.8 inclusive, the evaluator takes the median of three grades. If the assistant keeps the first answer after a retry, its original grade also serves as the final grade. Each question is reported as:

| Result | Meaning |
| --- | --- |
| Rescued | The first answer failed and the retried answer passes |
| Degraded | The first answer passed and the retried answer fails |
| Worse | Both fail, but the retried answer scores lower |
| Unneeded | The answer was investigated although it already passed |
| Missed | The answer failed, but review let it through, so nothing was investigated |
| Unchanged | Anything else, such as a pass left alone or a failure the retry did not fix |

```sh
uv run --group eval python -m evals.assistant
uv run --group eval python -m evals.assistant --case winter-outlook-update
```

A run calls OpenAI and Cohere for every answer, the faithfulness judge for live review, the investigator for flagged answers, and the correctness judge for grading. Runs are paced for a Cohere trial key, and a retry takes a second slot. Live runs, per-question results and a summary are saved under `data/assistant-eval/<timestamp>/`, and the results file is rewritten after every question, so an interrupted run keeps what it finished.

`--workers N` runs N questions at once as threads that share one copy of the index; use it with a production Cohere key and `--pace 0`.

`--index NAME` runs every step (research, review, investigation, retry) on a named index instead of the full one, and records the name in each saved run and in `summary.json`.

`--as-of YYYY-MM-DD` sets the date the research agent is told is today, which decides what "now", "latest" or "this winter" means; pin it to the date the references assume. It defaults to the day the run starts, is kept for every question and retry of the run (even across midnight), and is saved in each saved run (`as_of`) and in `summary.json`. The answer-quality pipeline (passed to its collection step), the research agent eval and the quality gate take the same flag; a gate rerun of errors uses the date its run saved.

One run is a noisy measure of a single question: in the latest release run, 9 of the 20 questions passed in some repeats and failed in others. Two single runs therefore cannot be compared question by question. `--repeats N` runs the selected questions N times in one command. Each repeat keeps its own `results.jsonl`, `live/` and `summary.json` in `run-1/`, `run-2/` and so on, and the top-level `summary.json` combines them: per question, how many repeats passed on the first and on the final answer; the mean, minimum and maximum final pass count across repeats; and which questions passed every time, failed every time, or flipped. A question that errored in a repeat is counted over the repeats where it was graded. With the default of one repeat the folder keeps the flat layout above.

```sh
uv run --group eval python -m evals.assistant --repeats 3 --workers 4 --pace 0
```

Each result also says whether the reference facts reached the model, which separates a retrieval problem from an answer problem. `facts_seen` gives every fact of the case a status, judged on the passages in the context of the first and the final run:

| Status | Meaning |
| --- | --- |
| Seen | The fact's reference passage, or a `-context` or `-table` expansion of it, was in the context, or the fact's quote appears in a passage of the same document |
| Figures | Neither, but every number in the fact appears in one context passage; another passage may state the same fact, so it needs a manual read |
| Missing | Neither |

`failure_kind` is empty when the final answer passes. Otherwise it is `retrieval` when some fact is missing, `check` when none is missing but some are only figures, `answer` when every fact was seen, and `no_reference_facts` for unanswerable or personal questions that have no reference facts. The summary counts each kind. The labelling is in [`facts_seen.py`](../evals/assistant/facts_seen.py).

## Evaluate investigations of forecast changes

The [investigation evaluation](../evals/assistant/investigations.py) runs the 17 [investigation cases](../evals/benchmarks/README.md#investigation-cases) through the full `rag_assistant` graph. Each run gets what the API gives an investigation: the prepared question, the two checked figures, and the cutoff both as the search limit and as the day the run takes as today. The API only answers; this also reviews, investigates and retries, so that those paths are checked too. Follow-up questions about a change are not run.

A case passes when all of these hold:

- The final answer is correct against the reference explanation (the correctness rubric, at 0.7).
- Nothing given to a model is dated after the cutoff.
- Everything given to a model was recorded, so the check could read it.
- For a change the archive cannot explain, the answer says so with an evidence gap. A refusal also counts as correct there, without the judge, since it invents no cause.

The leakage check ([`leakage.py`](../evals/assistant/leakage.py)) covers the candidates sent to the reranker, the passages shown to the research agent in every attempt (a discarded retry included), the checked figures, what the investigator's archive lookups returned, and each run's own cutoff. It takes dates from the passage corpus and the archive, not from the saved run. An undated or unknown passage counts as a leak. A run or investigation that left no record, such as a retry that raised, is listed under `unrecorded`: the case does not pass, but it is not counted as a leak.

```sh
uv run python -m evals.assistant.investigations --archive PATH
uv run python -m evals.assistant.investigations --archive PATH --case brent-hormuz-onset
```

`--archive` needs the forecast values table. The cases are checked against it before anything paid runs, and a case that does not hold stops the command. A run calls OpenAI and Cohere for every answer, the faithfulness judge for live review, the investigator for flagged answers, and the correctness judge for grading. Runs are paced for a Cohere trial key (`--pace 0` with a production key), and `--index NAME` answers from a named index. Saved runs, `results.jsonl` and `summary.json` go to `data/investigation-eval/<timestamp>/`.

## The daily briefing's test days

The daily briefing is judged on 20 past days chosen before it first ran ([`evals/briefing/`](../evals/briefing/)): 12 development days in `development.json`, which changes are made on, and eight held-out days in `held_out.json`, run once when the design is fixed. The held-out days come after the answer model's knowledge cutoff, with a month's gap, so the model cannot know their news. Eight earlier held-out days, from before that cutoff, are kept in `older.json`: they are scored and reported on their own with the warning that the model may know them, and never mixed into the main score. They follow the rules for a single day and share no day with the other lists, but count for none of the rules about the 20. Each day has a cutoff and a list of entries.

`model.json` names the exact answer model the days were chosen for (`gpt-6-luna`), its documented knowledge cutoff (18 May 2026), and where and when that was read. It is part of the version. A held-out day less than 30 days after that cutoff is refused, and so is a run with another model (`load_model`): a later model may know the news. OpenAI publishes no dated snapshot of this model, so a scoring run must also save the model name each response returns.

- **Entries** are `required` or optional. An optional entry earns nothing and costs nothing. Each says why it matters, where it was published, whether that is official or secondary reporting, whether the archive holds it, and the availability level of its evidence at the cutoff (`confirmed`, `estimated` or `unknown`).
- **Facts** are what a briefing must get right about an entry, each with its own quotes, so a right story with a missing detail can be told from a wrong one. A figure the source writes another way has its `reading` explained. One briefing item may cover the facts of several entries. An entry's `grading` says which other wordings are right and what is wrong.
- **News of the day** is news that a source published on the day. An event of an earlier day counts only when it was first reported anywhere on the day, or when an official source first published or confirmed it on the day. A later report, reprint or press roundup of news already public does not count; such an entry can only be optional. Dates are UTC.
- **Time of day.** A day runs from midnight to midnight UTC, so it includes the US market close. A price move belongs to the day it happened, and a reprint the next morning does not move it; a weekly move belongs to the day its entry is on. The day's close is right unless the entry is about a price during the day. An earlier price is right when it is given as a price during the day.
- **Votes** on a rate decision may be added and are never needed. A change of rate needs the new level. A hold needs only the decision, and a level that is given must be right.
- **Earlier figures.** The figure for the period before may be added to an inflation figure and is never needed. A direction that is given must be right.
- **Figures** may be rounded if the rounded figure is still true of the source. A fact with two parts needs both.
- **Other stories** that a briefing covers and supports, and that are on no list, cost nothing.
- **Corrections** published after the day and **errors in a source** list the responses that pass, fail or show a leak. A correction is quoted from the archive (`document_id`), or from a page outside it (`url`), copied by hand on its `checked_on` date. An error is quoted from its entry's own source. A leak caused by the test set-up, such as a later notice handed to a model, is counted apart from wrong answers.
- **Accuracy and fidelity** are reported apart. Pass and fail judge accuracy against what was known on the day. A figure that the source got wrong is a factual error even when it was copied faithfully, if the right figure was already published or the wrong one is plainly impossible; the source error is flagged as well, and the required facts that are stated correctly keep their credit. A published figure that was revised, or found to be wrong, only after the day is not an error. Whether a briefing says what its evidence says is a separate result.
- **Quiet days** list no entries. `restraint` means documents exist and none is important enough: the picking call may run, and nothing after it. `empty` means nothing is new: no call, no search and no spending. An empty day is a pass or fail of its own and is left out of every news score. A quiet day whose night failed or was capped before it broke either rule (its picking call failed, say) is not tested, never passed.

Coverage is reported over three groups together ([`coverage.py`](../evals/briefing/coverage.py)): every required entry (overall), those the archive holds (archive), and those from the sources the nightly run collects today (production). The archive holds Clean Energy Wire and the US inflation releases, which the nightly run does not collect, so archive coverage alone would overstate what visitors get. The three are never merged, and days are never chosen or replaced by what the archive holds, so a story the pipeline cannot reach still counts in overall coverage. A day whose required entries are all outside a group has no recall for that group: it must be reported as not available, not as 0% or 100%. The scoring run gives results both over all entries and as the average of the days, so crowded days do not decide them, with quiet days apart, and factual errors apart from statements the evidence does not support.

The held-out and older lists stay out of development. The everyday check verifies their fingerprints without parsing or showing their contents. Recording a version checks every list, and names a held-out or older day only by its number. Do not open those files while changing the briefing.

```sh
uv run python -m evals.briefing
uv run python -m evals.briefing --record "What changed and why"
uv run python -m evals.briefing --approve development NAME
```

The command only reads the archive and is free. On its own it checks the development days and that no file changed since its version. `--record` checks every file in full: the split, every quote against the copy of the document that was available on the day, the dates and the availability levels. Quotes from pages outside the archive, those of source errors included, were copied by hand on their `checked_on` date and are not checked again. `versions.json` keeps every version with its fingerprint, and loading a changed list fails until the change is undone or recorded. `--approve` notes the person who checked one list by hand, `development`, `held_out` or `older`. A list keeps its approval until it changes. The paid run that scores the briefing must refuse a list nobody has checked.

### Scoring the test days

```sh
uv run python -m evals.briefing.score --demo --out FOLDER
```

Before a paid pass, check the archive it would read, which is free:

```sh
uv run python -m evals.briefing.audit ARCHIVE
```

It replays each development day by the test's own rules and says what the day's list offers, what its searches could find, what was kept from them because no reader had it then, and which required stories the archive lacks. It exits with status 1 if a listed document could not be found by the day's searches, or if they could find one the leakage check would report ([`audit.py`](../evals/briefing/audit.py)).

A change to what picking is shown or told can be tried without a whole paid pass:

```sh
uv run python -m evals.briefing.picking_trial ARCHIVE
```

It is free as written: it replays each development day's two lists and prints how much of each picking would be shown and the most the calls could cost. With `--most USD --yes` it asks picking alone, once for each list, and says which required stories were picked, which were not and what was picked on days without news; it stops before any call that could take it past `--most`. The same list can be answered another way each time, so `--times N` asks every list N times over (1 to 5) and counts each round apart. `--against RESULT` shows beside each story whether an earlier development pass picked it. A story counts as picked when a pick names the document or value it rests on, so whether the briefing would tell it still needs a development pass. The paid calls wait for Karim's yes ([`picking_trial.py`](../evals/briefing/picking_trial.py)).

The scorer ([`run.py`](../evals/briefing/run.py)) runs each day twice, as if it were that day: an archive run offered every archived source and a production-equivalent run offered only the nightly sources. The production run's research reads only those sources too: every other publisher the archive or the passage corpus holds is withheld from its searches, and every reranker candidate and passage shown to its research is traced to its publisher afterwards; any from another publisher is counted as an input from outside the run's sources, and that run's figures are then marked not valid for the production group. Each run replays the day's list as the nightly run would have had it at midnight UTC ([`replay.py`](../evals/briefing/replay.py): the copy of each document available by then, values first seen that day, each with its availability level; unknown material is left out), makes the briefing with the night's own code, and is graded. Its searches follow the same rule ([`copies.py`](../evals/briefing/copies.py)): a document changed after the day is searched as readers had it when the archive kept that copy, and is not found at all when it did not. An edit counts by the publisher's own words too: an EIA article that says "This article was updated" without a day was edited at an unknown time, so neither the list of its day nor a search offers it, and a required entry that rests on it alone is not evaluable, even if the reference list gives it a level. The leakage check then uses the same rule on what every model call received, so a copy it reports means a search went wrong. A judge ([`judge.py`](../evals/briefing/judge.py)) then grades the finished items. It is asked four kinds of question, each shown only what it needs:

| Question | What the judge is shown |
| --- | --- |
| Facts: is each required fact of an entry covered, missing or wrong? | The number and finished text of every item, and the reference entry |
| Outcome: which listed response to a correction or source error does the briefing match? | The number and finished text of every item, and the listed responses |
| Items: which statements and figures does an item's own evidence not support, and which item repeats another? | Every item's sentences with the claims and figures they rest on (each claim with its quotes, the title and date of each source quoted, and the outlet that reported it when only outlets support it) |
| Source: was a wrong fact already wrong in the source? | One item that states it, with its text, claims, quotes and figures, the fact as the reference has it, and the item's words that state it otherwise, when known |

So a fact that stands only in the notes behind an item, and not in its text, is missing: a reader never sees it. The source question is asked once of each wrong fact, about the first item the judge named for it whose words were found (else the first it named), and of no other fact.

For each covered or wrong fact the judge copies the words of the items that state it (its excerpts), and code looks for each one in the finished text of an item the judge named, as the judge was shown it (personal data screened out). It must stand there as an unbroken run of whole words and numbers. Quotation marks, dashes and spaces are read alike; any other difference fails, such as another case, a changed figure or a minus sign left out. A covered fact with an excerpt that is missing, empty or not found is unreadable, not covered: if no other fact of its story is covered, the story counts as missed against the pass mark. A wrong fact stays wrong without a usable excerpt. A response to a correction or source error graded fail or leak needs one excerpt found in any item, or it is listed as unreadable. Code can show that the words are there, not that they state the fact, so the report gives them beside each credited and wrong fact for a person to read, lists each fact whose verdict could not be read with the reason, and counts the credits that failed only on their excerpts. It also lists the unsupported statements the judge found in items written on quiet days, or says that a day's check could not be read; no score counts them.

Pass and fail measure factual accuracy. A fact stated otherwise than the reference is wrong, a factual error, even when the source the briefing was given was itself wrong; the source question then says of each wrong fact whether the item stated it as the claims and figures it rests on do (`as_in_source`). If it did, the wrong fact is also a source error: the briefing faithfully repeated a source that was wrong. If it did not, it is also a fidelity error. Credit is per fact: an entry with some facts covered is partial and appears for recall even beside a wrong fact, facts covered counts every covered fact, and only an entry with no covered fact and a wrong one is graded wrong. The report gives each run in four parts that are never mixed: coverage (recall, facts covered and why the rest was missed), factual accuracy (wrong facts with how many are source errors, and corrections and source errors graded fail), evidence fidelity (whether each item matches its own claims, figures and quotes, whatever the truth: the judge's unsupported statements and figures unlike the item's own, plus the wrong facts not stated as the item's source did) and leakage (corrections graded leak, later material in any model's input, and inputs from outside the run's sources). Fidelity never enters pass, fail or recall.

Code then gives every missed required entry and every fact not covered (missing or wrong) of any other entry one cause; a wrong fact gets its cause the same way, and a source error is marked beside it rather than replacing it (its cause follows the reference's true wording, so it names the step where the true fact never reached the run, usually that no passage shown held it) ([`causes.py`](../evals/briefing/causes.py): coverage gap, collection failure, selection failure, retrieval failure, generation failure, unchecked, provider failure (picking, research, writing or checking) or unknown, each with the step it names), and checks everything every model call received for later copies, later figure versions and later corrections ([`leakage.py`](../evals/briefing/leakage.py)). A fact counts as shown when a passage holds the reference's quote, or when another passage of the same document on the same topic gives all its figures and dates, and as drafted when a claim quotes it or gives all the figures of the entry's facts; matching figures can still be about something else, so the detail says when a fact was found by them alone. A fact without a figure is known by its quote alone, and its detail says so too. A story whose document was picked, but which no question asked about and no passage told, is a selection failure (not asked for). When research's own figure check left out the statement that told a fact, the detail says what its sources did not give, and the report counts the statements that check sent back and left out. An entry may list `same_evidence`: other archived documents holding the same evidence, checked by hand. An entry may also name EIA values as its evidence (`figures`: the series as the list or the archive names it, the day the value is for, and whether it is a value, a move or an outlook change), instead of or beside a document; a missed fact then follows each value's own path (coverage gap when the run lacks the EIA data API or the list never offers that value, collection failure when no version was available by the cutoff or the list left it out, selection failure as for a document, retrieval failure when a pick named it but it was not handed in to its research, generation failure at the last step that still had it), and the fact gets the cause of the path that got furthest, the document's on a tie, or unknown when any path is unknown. A covering item resting on a named value has used the entry's evidence.

A fact written into an item that the night's sentence check then dropped without checking it is `unchecked`, never a generation failure, with the step that says why: money ran out (checking's share of the cap), answer unreadable (the checking model's answer could not be read), call failed (a check or repair call failed other than by the provider, which is a provider failure), or cause not known when the record says unchecked but not why. An item a check ran on and failed before the money ran out or a call failed stays a generation failure, since its sentences were flagged. It ranks between a generation failure at writing and one at the sentence check when paths are compared. The report lists these facts apart from generation failures, with a count and the note that they are not the writer's fault, and gives each night's state, the items it lost unchecked and why, and the problems the night reported itself. An unchecked item was never published, so it is never a factual or fidelity error.

It refuses a list that differs from its fingerprint, a list nobody has checked, held-out and older days until `frozen.json` beside the lists names a commit the code still matches (everything under `evals/`, `scripts/` and `api/`, `sources.json` and `uv.lock`) and a complete development pass by the same judge has run on that same code, and a model other than the one `model.json` names. Each result is a new folder holding the configuration, the reference version, every list, draft, research run, verdict, cause and leak, `scores.json` and `report.md`. The scoring rules and thresholds are in [`scoring.py`](../evals/briefing/scoring.py).

The held-out days are the final test, and they count once ([`final_test.py`](../evals/briefing/final_test.py)). They are scored only by the scoring rules, judge's instructions and judge model Karim approved (`gpt-6-luna`). Run them in a checkout of the commit the development pass ran at, with its result in the same results folder. The rules are these:

- A held-out pass is written down before anything of it runs, in `briefing-final-tests.json` in the git folder that every worktree of the checkout shares. A later pass is a repeat even with another `--out`: the command refuses it before anything is spent, and a repeat run in any other way cannot be recorded for publishing, nor accepted by `briefings on`.
- A pass that stopped, or whose judge gave answers that could not be read, is completed with `--from RESULT`, which counts. Every night that ended is taken as it is, even one with a failed rerank; only those in which the provider lost a required story, whose failed reranking stopped the pass, or that never ended and so were never judged, are made. The judge's answers are saved as they come (`judge-answers.json` beside each night), those that could be read stand, and the judge is asked only for the rest: single facts of an entry when only those could not be read. The code, the lists, the judge, the archive and its passages must be the same as before: `result.json` holds the checksums of the archive and the passages, and another copy is refused. If that pass must be completed in turn, give `--from` the newest result: a second completion of the same pass is a repeat.
- `result.json`, the record for publishing and `briefings on` say when a test was completed that way, and how many nights and answers that touched.

`--from` cannot finish a pass if OpenAI changes the version `gpt-6-luna` reports before the pass is complete: the briefing and the judge must each answer the whole test in one version, so the completing pass stops at the first run with another. The final test then stays unfinished unless the earlier version answers again.

What cannot be noticed is a final test run in another clone or on another machine before it is recorded, or one whose results and list were deleted. A fault found in the code after the final test cannot be fixed and tested again on the same days: that needs new days.

`--demo` scores three invented days (a crowded news day with a later correction, a bulletin whose wrong figure the briefing repeats and a storage item dropped unchecked when checking's money runs out, a restraint day and an empty day) with fake models and a fake judge, in a new folder under `FOLDER`, and prints the report: it is free and touches nothing in `data/`. `python -m evals.briefing.score PART [--judge-model MODEL]` prints the most a paid pass of the part could spend and calls nothing: the nights' maximum (every night at its whole $0.10, a quiet day's too, since a restraint day's picking may still pick and an empty day's list is known only once replayed), with a judge model the judge's most (its most calls, if every run leaves finished items: per run one facts call and room for one source call per required entry with a known level, one items call and one per listed correction or source error, each at its largest request and every output token) and their total. For development with gpt-6-luna as judge: nights $2.40, judge $1.02 (116 calls at $0.0088), $3.42 in all; a lower `--most` is allowed, down to $1.12 (one night and the judge's most). The part's refusals stop it first. `python -m evals.briefing.score PART --judge-model MODEL --most USD --yes` runs the paid pass ([`paid.py`](../evals/briefing/paid.py)) into `data/briefing-eval/` (or `--out`). With `--archive PATH` the pass reads a folder of its own instead of `data/` (the dry run checks it too): the archive at PATH and the full and public passage corpora, keyword indexes and Chroma beside it, with results in `briefing-eval/` beside it (or `--out`). Before anything is called the folder is refused if anything the pass writes would lie under the repository's `data/` (the results, the archive's writer lock and check-out file, each keyword index's lock, each index's Chroma folder, which Chroma's client may write to), compared as the filesystem sees it (the path resolved, then the same device and inode as an existing ancestor), so other capitals, the `/System/Volumes/Data` spelling, `..` and links are caught, or if its pieces do not belong to its archive: the archive must be recent enough, each corpus, keyword index and collection must exist, every passage's snapshot must be in the archive with the same content hash and URL, each keyword index's `CURRENT` must name a generation folder (by the 32-hex name the index builder gives it) holding its catalog, the catalog must be an exact copy of its corpus (by digest, so text changed under the same ids is caught) and its model must be whole and score that many passages (a missing file would only give no keyword results), and each collection must hold a vector for each passage by count, with 50 sampled vectors carrying the corpus's snapshot and content hash (about half a minute on the real folder); `score_paid` checks the folder again under the archive's lock and takes only the corpus beside the archive. Run from a git worktree, the main checkout's `data/` is protected too. Each run gets the night's real models (`scripts/briefing/models.py: make_models`) made when its night starts, metered against that run's own night spend in its own store, the same record the night plans on, so the two runs of a day and two passes never share or reuse what another bought; the archive run's research reads the archive's full index, and the production run's reads the public index the nightly run answers from, with the non-nightly publishers withheld as well. The judge is one model named on the command line, with no default, called through a metered client that never retries and waits at most 240 seconds for an answer (the briefing's own calls wait at most 120; a call that times out counts at its most), at most 8,000 output tokens a call (reasoning counts towards them) and a request of at most 48,000 bytes (a longer one is not sent and counts as unreadable). Its spend is saved as it goes in `judge-spend.json` in the pass's result folder, the way a night's is: each call is written at its most before it is sent and settled after, a call that never ended counts at its most, and a record that cannot be read counts as the judge's whole share and is never written over. What it is sent is screened as the briefing's own inputs are (personal data redacted; an input that tries to give instructions is not sent and counts as unreadable). An answer that is not JSON or was cut off is recorded as unreadable, never guessed: that entry is left out of recall and listed apart. Any other answer is read part by part, so a badly formed part never hides an error the rest names: a wrong fact counts as wrong even when the judge named no item for it or its source question has no readable answer (it is then listed as neither a source error nor a fidelity error), a finding on an item counts in whatever form it is written, a fact without a readable verdict is left out and counted beside the factual errors, and every answer is saved whole in `day.json`, and a judge call that could pass the judge's share, or that keeps failing, stops the pass. Each night is saved whole (`night.json` beside its list and store) before the judge is asked, so `--from RESULT` can take the nights an earlier result paid for: they are copied into the new result and graded again, with the answers the same judge gave about them kept, only the others are made, and the most it could spend counts only those and the judge at every call. A night in which the provider lost a required story is made again, as is one whose failed reranking stopped the pass, that another version of the model answered or that never ended; any other is graded as it is, and does not stop the pass. It is refused when the nightly sources, the archive or its passages differ, or when nights are still to be made and the briefing's code changed since. `--most` is the pass's one maximum and must be at least one night and the judge's most: the judge keeps the most it could spend as its share, and the nights get what their real spend leaves. Before each run's night starts, the pass refuses to start it if what it has spent so far (the nights' and the judge's records), plus that night's whole $0.10 and the judge's unspent share could pass `--most`, so a `--most` below the total can still finish a pass whose nights spend less than their most. One pass runs at a time: it holds the archive's writer lock, as the nightly run does, and is refused at once if another run holds it (nights running at the same moment do not see each other's spending); its nights run one after another. It refuses an archive older than version 7 (the EIA values table the replay reads), naming the version it found, before anything is called. `result.json`, `scores.json` and the report are saved after every run, marked in progress until the pass ends, so a pass that breaks off keeps the runs already paid for. A pass that is killed (the process ends, not an error) can leave `result.json` and the report at the last finished run while more was spent; the spend files hold the true total: `days/<day>/<run>/store/spend/*.json` for each night and `judge-spend.json` for the judge, each call written before it is sent, so add those up after a kill (the report names them too). When it stops, it saves what it scored, and the report says before, during or after which run it stopped and why, and that its figures cover only the runs it finished (a run the judge stopped during has its night's spend counted but is not scored); an unexpected error in a run stops it the same way, naming the run and the error. What the provider lost (a timeout, outage or failed call that stopped the night in picking, research or writing, failed a question's research or failed an item's check) is a provider failure, never the briefing's: those required entries are left out of recall and listed apart, with the nights, questions and checks it failed; two runs in a row with such a loss stop the pass, since an outage would otherwise pay for nights that only fail (a missed entry it lost is left out of recall, a missing fact it lost out of the facts, and the rest of a partial entry still counts); a judge call the provider fails is tried again after 5 and then 30 seconds, each try reserved in the judge's share, and one that still fails stops the pass. A night that failed because the model's own answers could not be read (cut off at the output limit, or not JSON; an answer wholly inside one markdown code block is read) counts against the briefing, and two such nights in a row stop the pass, a run that called no model neither counting nor breaking the row. A refused key stops the pass at once: OpenAI's (401 or 403) at picking, research (and its query embeddings), writing, checking, repair or the judge, or Cohere's at reranking. The refused call is the last one sent (every later call of that night raises without a request; the one gap is a research question that already holds a draft answer, which returns it, so the refusal is noticed one call later), that run is not scored, and the report says, for example, "the OpenAI key was refused in picking: AuthenticationError: …; nothing more was called". A pass without a Cohere key is refused before anything runs. Reranking is watched in a scored pass only: each run's research reranks through a client that counts its searches (a month search once per month) and the ones whose reranking failed, including a ranking Cohere returned incomplete (`paid.RerankWatch`, given to `make_models` as its Cohere client). A rerank Cohere fails is sent once more, as on a real night, and its search counts as failed only if that try fails too. A failed search keeps the fused order, as a real night's does, and the count is shown beside the run's figures ("Reranking (Cohere): 1 of 4 searches failed and kept the fused order, …") and saved in `result.json` and `scores.json`. The pass stops after a run whose every search failed reranking (when it made two or more: a day may offer a single document, and one timed-out search is no outage), or after two runs in a row that searched and each had a failed one (a quiet day neither stops nor breaks the streak), so an outage or a rate limit cannot pass as the briefing's weakness. A real night is unchanged. A bulletin corrected after the day is offered as the edition readers had that day, under the bulletin's own document id, and a copy the archive lacks is left out as `copy_missing`, never a crash. The night's research then searches that edition, not the later one: the list's `stand_ins` (each other searchable copy of an offered document, with the copy offered) go into every search's filters (`SearchFilters.stand_ins`), so the later copy is never shown and the offered one is searched in its place, labelled with the later copy's reference month when it has none of its own (on 21 May 2025, snapshot 317 for 316; both are already embedded, so nothing is paid for). A pair whose offered copy the searched index lacks is ignored, so no document is lost to the search. Every other document changed after the day is searched the same way, in the copy readers had; when the archive kept no such copy, no search of the day finds the document (a listed replay limitation). Each recall line says how many entries it left out (lost to the provider, or a judge's answer unreadable) and what the recall would be if they counted as missed. A quiet day whose night failed or was capped before it could show anything (its picking call failed, say) is not tested, never passed. The model version is frozen for the pass: `model.json` names `gpt-6-luna`, of which OpenAI lists no dated snapshot, so that name is called, and the model each reply reports (the briefing's calls and the judge's, apart) is saved in `result.json` and the report. A briefing reply naming anything but that model or a dated snapshot of it, or a version other than the pass's first (for the briefing or the judge), stops the pass after the run that saw it, the same way; that run is saved but left out of the figures. A held-out or older result answered by another version than the newest development result that recorded one says so at the top of its report. A paid pass waits for Karim's yes, after his review of the scoring rules, the judge's instructions, the approval gates and the cost.

## Check the news labels

The [label check](../evals/news_labels/) compares the rules that give news items their topics and region
(`scripts/sources/news_labels.py`) with labels given by a person. It is free and offline, and only reads the archives. Neither check so far has passed as measured; the labels are on the site because Karim accepted the corrected rules as v1 ([results](#results-of-the-label-checks)).

```sh
uv run python -m evals.news_labels sample --archive PATH --out FOLDER
uv run python -m evals.news_labels compare FOLDER FILLED_SHEET
uv run python -m evals.news_labels sample --archive PATH --out FOLDER_2 --exclude FOLDER
```

`sample` draws 50 documents that the news list could hold, the same ones each time for the same archives and rules, and takes `--archive` more than once.
It takes at least two of each publisher in the list, eight of each topic and each region, five with several topics and five with none.
The groups are counted by the rules' labels, since there are no others yet. A group with too few documents is named with its count and not filled up.
Half of all documents, picked by a hash of their ID, are never drawn: the rules were written on those.

It writes `sheet.json` and `sheet.csv`, the same sheet twice, to fill in either one: topics (several, or `none`) and a region for each item.
`do-not-open-before-labelling.json` holds the rules' labels and the groups.

`compare` refuses a sheet that is incomplete or of another sample, and rules that changed since the sample was drawn. It saves the filled labels as
`labels.json` before comparing, and does not accept others for that sample afterwards. The rules pass when:

- the region is right on at least 48 of 50, and no UK item is labelled US or the other way round;
- over all topics, at least 90% of the labels given are right and at least 90% of the right ones are given, and no topic is below 80% on either.

A sample of fewer than 50 items can fail but not pass, and a group that was too small is named beside the verdict. Until the rules were
frozen, a failure meant correcting them, then checking them on a second sample that leaves the first one out (and, for a third,
`--exclude` the second: what that one left out stays out).

The first check (50 items) passed on oil, gas and region and failed on electricity and renewables. The fixes agreed after it
(an item about wind, sun, water or another renewable source is renewables, not electricity; Great British Energy is renewables; nuclear fusion and electric or hybrid cars are no topic) were checked on a recheck of 20 fresh items instead of 50:

```sh
uv run python -m evals.news_labels sample --recheck --archive PATH --out FOLDER_2 --exclude FOLDER
```

It takes items outside the development half and every excluded sample so that each fix is exercised: at least 4 whose title or
opening words name a renewable source (wind but not "wind down", solar, hydro, geothermal, tidal), 3 naming Great British Energy or
GB Energy, 3 naming fusion, 3 naming electric or hybrid cars or EVs, and 4 naming electricity (electric, grid, nuclear, power plants,
batteries) and none of the other groups' words; then any item naming these words, up to 20. An item counts towards every group it
names. The groups are found by the words, not by the rules' labels, so the rules cannot choose items they get right. Within each group
the publishers are taken in turn, each in an order of chance fixed by the attempt. A group with too few items is named with its count,
and the rule is saved with the sample. `compare` sees that it is a recheck and passes it when
electricity and renewables are each at least 80% right on both counts, all topics together at least 90%, no UK item is labelled US or
the other way round, and at most 1 of 20 regions is wrong. The verdict says that oil, gas and region rest on the first check. A recheck
of fewer than 20 items can fail but not pass, and `sample --recheck` refuses to run without `--exclude`.

### Results of the label checks

**As measured, both checks failed.**

| Check | Rules | Topic labels given that were right | Right topic labels that were given | Region right |
|---|---|---|---|---|
| 50 items, 2026-12-21 | The original rules | 43 of 51 | 43 of 46 | 49 of 50 |
| 20 items, 2026-12-22 | After the first fixes | 18 of 22 | 18 of 25 | 20 of 20 |

After the recheck Karim settled the definitions (2026-12-22): nuclear is electricity only, wind and solar are renewables only,
and an item that covers several topics gets several labels. So an item about a renewable source is also electricity when it names electricity in its own right: nuclear
power, coal-, gas- or oil-fired power, the grid or transmission lines. "British thermal units" is no longer read as Britain.

**Retrospective, not independent accuracy.** These are the same items with the v1 rules and the definitions settled on 2026-12-22:

| Items | Topic labels given that are right | Right topic labels that are given | Region right |
|---|---|---|---|
| The 50 | 46 of 47 | 46 of 46 | 49 of 50 |
| The 20 | 20 of 22 | 20 of 21 | 20 of 20 |

They do not say how well the rules label new articles: the rules were corrected from the 50, and six of the 20 answers were changed to the
settled definitions after the result was known.

Karim accepted the rules as v1 on that basis (2026-12-22). They are frozen: they may change only to correct a materially misleading
label, such as a US story labelled UK. The 90% limits above stay the target for an independent check, on articles nobody has used yet.

## Run the quality gate

The [gate run](../evals/gate/) asks the visitor questions (`evals/benchmarks/visitor.json`) of the answering step only, `run_question` on the public index: no review, investigation or retry, since visitors get the first answer. Questions run one at a time and nothing is graded against a reference; the answers are read by hand. It is a paid run.

```sh
uv run python -m evals.gate
uv run python -m evals.gate --case uk-inflation-now --pace 0
uv run python -m evals.gate --rerun-errors data/gate-runs/<timestamp>
uv run python -m evals.gate --verdict data/gate-runs/<timestamp>
```

The run folder, `data/gate-runs/<timestamp>/`, holds every saved run (`answers.jsonl`), one row per question (`results.jsonl`: outcome, seconds, each model call and search with its seconds, tokens and estimated cost) and `summary.json`: the question file, index and pace, outcome counts (cited answer, evidence gap, refusal including a declined or over-length question, citation failure, error), the median wait against the 30 second target and the questions over it, the median model call and search, total tokens, and the estimated model cost (prices in `PRICES` in `run_figures.py`, unverified; reranks and embeddings are not priced). A question that raised, such as a timeout or a provider failure, or that found no index to answer from, is an error: it is listed apart, left out of wait and cost, and `--rerun-errors` asks only those questions again, on the index the run used. `--index NAME` answers from another named index.

The run also writes `review.md`, a sheet with each question's answer, outcome and quotes (for a citation failure, the draft the check refused), to be marked by hand: every answer gets a Mark (`correct`, `incomplete` for incomplete but honest, `wrong` for wrong while looking right, `refusal` for a reasonable refusal), and every failure (a citation failure, or an answer marked `incomplete` or `wrong`) a Cause (`not-shown` for a needed passage not shown, `misquote`, `dropped-fact` for an answer that dropped a fact, `wrong-route`). A rerun of the errors keeps the marks of answers that did not change, and stops before asking anything if the sheet holds a mark or cause it does not know. `--verdict FOLDER` reads the filled sheet, makes no API calls, and saves `verdict.json` beside it: `fail` when more than 2 questions end in a citation failure or any answer is marked wrong while looking right, otherwise `incomplete` while an answer is unmarked, a failure has no cause or an error was not rerun, otherwise `pass`; with the counts of marks and of failures by cause. The filled sheet stays in the run folder as the run's human grades. The logic is in [`review.py`](../evals/gate/review.py).
