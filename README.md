# RAG Research Assistant

Ask questions about public energy and economic releases and follow each answer back to the publisher’s evidence. The assistant searches versioned snapshots with BM25 and Chroma, combines their rankings with reciprocal rank fusion (RRF), reranks candidates with Cohere, and uses a LangGraph agent to inspect passages, PDF tables, and workbook cells. Each supported claim includes a quote that the application checks against the saved evidence.

## Evaluation results

On the 20-question energy and economics release benchmark, **14 first answers passed and 15 final answers passed**. The complete assistant ran without a reference answer. Afterwards, the correctness judge graded the answers against the references using rubric v3 and a 0.7 pass threshold.

| Measure | Result |
| --- | --- |
| Questions investigated | 5 of 20 |
| Answers rescued by a retry | 1 of 1 retried |
| Initially failing answers that review missed | 4 of 6 |
| Top-five retrieval quality (nDCG) | 0.394 with RRF, 0.594 after Cohere reranking |
| Required facts covered in the top five | 42.3% with RRF, 57.0% after reranking |

The retrieval comparison uses the 25 fully judged questions among 37 eligible development questions. In the release run, the investigator directed a retry to the Dates sheets of two EIA workbooks. The answer then identified both historical cutoffs and went from 0.0 to 1.0. On an oil-shipping question, the answer described the recovery across routes but missed the limits on rerouting oil around Hormuz. Review let that answer through.

The release run used the November 28, 2026 configuration before removal of the corporate-filings search option. The scorecard includes the model and rubric versions and per-question outcomes. [Evaluation scorecard](docs/evaluation-results.json)

## Run it locally

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then run the following command from the repository root. It sets up Python 3.12 and installs the locked application, test, and notebook dependencies in `.venv`.

```sh
uv sync --locked
```

**Try keyword search.** On a fresh checkout, collect a small date range, export its passages, and build the BM25 index. Collection needs access to the publisher, and the first export downloads the tokenizer vocabulary. If you already have the keyword index, start with the last command.

```sh
uv run python -m scripts.ingestion eia_news --since 2026-11-13 --until 2026-11-19
uv run python -m scripts.indexing --export-passages
uv run python -m scripts.indexing --build-keywords
uv run python -m scripts.indexing --query "natural gas storage" --keyword-only -k 3
```

**Ask the agent.** Set `OPENAI_API_KEY` and `COHERE_API_KEY` in your environment or the local `.env` file. Run the indexer to embed new passages, then build the keyword index from the exported corpus for hybrid search. If both indexes already cover your archive, go straight to the question. Embedding, reranking and answer generation use provider APIs.

```sh
uv run python -m scripts.indexing
uv run python -m scripts.indexing --build-keywords
uv run python -m scripts.rag_assistant "How much working natural gas was in storage in the Lower 48 at the end of the 2026 injection season?"
```

To see the first-stage hybrid results on their own, use `uv run python -m scripts.indexing --query "natural gas storage"`. Set `RAG_ANSWER_MODEL` to select an OpenAI Responses model with strict function calling. The default answer model is `gpt-6-luna`. The agent can take up to four retrieval steps before it must answer.

[agent.py](scripts/rag_assistant/research_agent/agent.py) wires the four nodes together. In [nodes.py](scripts/rag_assistant/research_agent/utils/nodes.py), `decide` binds the available tools to the [chat model](scripts/rag_assistant/research_agent/utils/models.py) and calls it with the conversation in `state["messages"]`. The graph routes each tool call to `search`, `read`, or `finish`. A failed citation check gives the model one chance to correct the answer. The [runner](scripts/rag_assistant/research_agent/runner.py) screens the question and supplies the index and monitoring context for each run.

## Run with Docker

From the repository root, start the assistant with Docker Desktop or Docker Engine and Compose v2.24 or later.

```sh
mkdir -p data
docker compose up --build --wait
```

Open [LangGraph Studio](https://smith.langchain.com/studio/?baseUrl=http://127.0.0.1:2024), select `rag_assistant` and enter a question. Compose binds the server to localhost, reads API keys from your local `.env` at runtime and mounts `./data` for the archive, indexes and evaluation results. Existing indexes are available immediately. Studio threads persist in a Docker volume. The first build downloads the CPU libraries for PDF extraction.

You can also use the CLI from the running container:

```sh
docker compose exec assistant python -m scripts.indexing --query "natural gas storage" --keyword-only -k 3
docker compose exec assistant python -m scripts.rag_assistant "What changed between the October and December winter heating outlooks?"
docker compose down
```

For an empty archive, follow the collection and indexing commands in [Run it locally](#run-it-locally), replacing `uv run python` with `docker compose run --rm assistant python`. To run an evaluation, use the same module and flags, for example `docker compose run --rm assistant python -m evals.benchmarks --split development`. On Linux the mounted `data/` directory must be writable by the container user (UID 1000).

## Run in LangGraph Studio

Start the local development server from the repository root with the same `.env` and indexes as the CLI.

```sh
uv run langgraph dev
```

Open the Studio link printed in the terminal, select `rag_assistant`, enter your question in the **question** field and submit. The graph runs `research`, then `review`, which grades the answer, and then `investigate` when a metric fails, the agent gives no verified answer, or the answer reports an evidence gap (see [Investigate a user's answer](#investigate-a-users-answer)). Expand the `research` subgraph to see `decide`, `search`, `read`, and `finish`, and the `investigate` subgraph to see the investigator's model and tool calls. The result includes the answer, retrieval steps, review and monitoring run ID. To flag the answer, send a **reason** in the same thread instead of a question; the graph goes straight to `investigate` for that run. When the investigator finds a retrieval or citation problem, `research` runs once more with its hint and the new answer is reviewed (see below). The CLI runs the same graph. Studio keeps thread state in the local `.langgraph_api/` directory. Press Ctrl+C in the terminal to stop the server.

When the research agent is about to give up after searches that were all filtered (by reference month or publisher), and has no cited claims, it is sent back once to search without those filters: an outlook question can be answered by a news article rather than by the outlook editions. If a step after that search fails, it returns the earlier draft instead. The run summary counts these as `search_nudges`.

### Experimental pre-answer coverage check

Start Studio with `RAG_COVERAGE_CHECK=on uv run langgraph dev` to try the check. It defaults to off. The first search also identifies the parts of a comparison or multi-part question. For a proposed answer, the graph checks named CPI editions against metadata when possible. For other requirements it asks Luna to compare the draft and screened passages with the original question. The graph can use existing passages to revise or spend one of its four search/read actions on a targeted search. It reserves the fourth action for that opportunity. Unsupported parts appear in the answer’s evidence gap.

Live and evaluation exports include a `coverage` field with the findings, action, follow-up parameters and any unresolved parts, accessible through the investigator. A reviewer error is recorded there and the validated draft is returned. Benchmark references are used only after answering. See the [development pilot](evals/benchmarks/README.md#pre-answer-coverage-pilot) for results and replay commands.

## Evaluate retrieval

Open the [retrieval evaluation notebook](notebooks/retrieval_eval.ipynb) and select the project’s `.venv` as the Python kernel. The default uv setup includes ipykernel and pandas. It starts with one case from the [eight-question pilot](evals/benchmarks/pilot.json). Set `split = "development"` in the notebook for the expanded development questions. The reference passage IDs refer to specific snapshots in the development archive. The notebook checks those IDs against your local index before collection. A small fresh archive is enough to try search, but matching snapshots are required to reproduce the benchmark.

The notebook compares BM25, dense search, RRF, and RRF followed by Cohere reranking. It reports nDCG@5, Hit@5, MRR@5, and coverage of the required facts. You can grade the pooled passages by hand or enable the OpenAI relevance judge and check its agreement with human grades. Human grades take precedence. Fresh ranking collection uses OpenAI and Cohere credentials. The search and judge switches both default to off. Rankings and judgments are saved under `data/retrieval-eval/`.

### Evaluate answers with DeepEval

The [80-question benchmark](evals/benchmarks/README.md) includes trend analysis, cross-document synthesis, and partial or missing evidence. Run `uv run python -m evals.benchmarks` to check the references offline. The commands below collect and score the eight original pilot questions.

```sh
uv run --group eval python -m evals.answer_quality.collect
uv run --group eval python -m evals.answer_quality.score
uv run --group eval python -m evals.answer_quality.summary
```

To collect a larger split, pass `--split development` or `--split validation` to collection. Pass the matching `--run-dir data/answer-eval/development` or `--run-dir data/answer-eval/validation` to scoring and summary. Reserve `--split release` until the configuration is frozen.

Collection calls the normal research agent once per question. It saves the answer, LangSmith run ID, expected facts, and screened passages actually delivered by search and read under `data/answer-eval/answers.jsonl`. For your own cases, pass `--dataset path/to/cases.jsonl` to collection with one object per line containing `question`, `expected_answer`, and an optional unique `id`. Use the same `--run-dir` on each command to keep a separate experiment.

Scoring reuses saved answers and calls the OpenAI judge for answer relevancy, faithfulness, contextual relevancy, and G-Eval correctness. Correctness reads the question as well as the answer and the reference: it requires what the question asks for, treats other reference details such as attributions or vote tallies as optional, keeps an answer that misses or hedges a required part below the pass mark, and scores a refusal low when the reference has the facts. Each score records its rubric (`correctness-v3`); a resumed run refuses scores from an earlier rubric. The judge defaults to `gpt-6-luna`. Set `RAG_EVAL_MODEL` or pass `--model` to select another judge. Full runs write scores and reasons to `scores.jsonl`. The summary writes `experiment.jsonl` and uses the original 0.7 pass threshold. Use `--sequential` for the original one-at-a-time scoring flow. To inspect one metric with its reason and pass status, run:

```sh
uv run --group eval python -m evals.answer_quality.score --case uk-inflation --metric faithfulness
```

The other metric names are `answer_relevancy`, `context_relevancy`, and `correctness`. Individual checks print their results and preserve the full scorecard.

### Run a benchmark and view the results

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

For a paid end-to-end answer evaluation, choose one command below. Each creates a separate experiment under `data/answer-eval/runs/`, collects model answers, scores all four DeepEval metrics, prints a summary, and writes a browser report. The terminal prints its path. The live agent and answer evaluations use Cohere after candidate retrieval. Passage search collects up to 50 hits per branch, fuses up to 40, and returns the top five after reranking. With reference months, each month's editions are searched separately and keep their best passage after reranking. Exact citation reads and workbook coordinates use their specified locations directly. Run summaries record rerank calls, latency and any search units reported by Cohere.

```sh
uv run --group eval python -m evals.answer_quality --split development
# Full benchmark after freezing the configuration, including the 20 release cases
uv run --group eval python -m evals.answer_quality --split all
```

The development split has 40 cases. The full run includes each of the 80 cases once. The runner shares the local Chroma collection across four concurrent questions. Each question keeps its own graph state and retrieved evidence. It saves each completed answer and checkpoints DeepEval scores after each batch of eight questions by default. Use `--concurrency N` to adjust parallel questions in both stages. Questions start at least 31 seconds apart so a Cohere trial key (10 calls a minute) is not exceeded; pass `--pace 0` with a production key. A change in concurrency keeps completed work reusable. For a model comparison, set `RAG_ANSWER_MODEL` for collection and use the same judge on both runs. New answer records include the answer-model name, total answer-model input and output tokens, calls with reported usage, and elapsed time.

Resume an interrupted experiment in its original directory. Replace the example path with the directory printed when the run started. Completed answers and grading batches are reused. An interrupted grading batch is scored again. For a different agent, judge, rubric, or index, start a new experiment.

```sh
uv run --group eval python -m evals.answer_quality --resume data/answer-eval/runs/all-EXAMPLE
```

### Evaluate the agent's actions

The answer evaluation scores what the agent says. The [research agent evaluation](evals/agent/research/) scores what it does: which tools it chose, with which arguments, and how many steps it took. It runs the agent once on each of 11 development questions in [the goldens](evals/agent/research/dataset.py), which list the searches a well-behaved agent makes. DeepEval records each run while the agent works, and seven metrics score it.

| Metric | What it checks | Judge |
| --- | --- | --- |
| Tool correctness | The expected searches were made: publisher and monthly-release lookup, compared exactly | No |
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

Each run calls OpenAI and Cohere for the 11 answers, plus the judge for four of the metrics. Step efficiency and task completion read the whole run, so they cost more per question than the answer metrics. Results, including each run's tool calls and the judge's reasons, are saved to `data/agent-eval/<timestamp>/results.jsonl`. The pre-answer coverage check is turned off for this evaluation. DeepEval keeps the recorded runs on this machine unless a Confident AI API key is configured. Set `DEEPEVAL_TELEMETRY_OPT_OUT=1` in `.env` to stop its usage telemetry. A Cohere trial key allows 10 calls a minute, so runs start 31 seconds apart; pass `--pace 0` with a production key.

### Evaluate the investigator

The [investigator evaluation](evals/agent/investigator/) checks whether the investigator finds the known cause of a failed answer. Its 13 [goldens](evals/agent/investigator/cases.py) are saved runs with a labelled cause, built the two ways failure-attribution benchmarks use: 7 real failures and 6 copies of a correct run broken on purpose. The real ones are 3 winter-heating answers (two searched only STEO editions and one also searched EIA news with a title filter that returned nothing) and 4 refusals from the development run, investigated as live review would, with no reference answer. The seeded ones are a judge error, a misstated figure, a search of the wrong publisher, evidence ranked below the cut-off, a justified refusal (BLS never published October 2025 CPI) and one left intact.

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

### Evaluate the whole assistant

The [paired evaluation](evals/assistant/) runs each benchmark question through the full `rag_assistant` graph as a user would: research, review, then investigation and one retry when review flags the answer. Like a real user question it carries no reference answer, so live review can only check faithfulness and whether the agent answered at all. Afterwards the benchmark reference grades the first and the final answer with the correctness rubric. When the first score falls between 0.6 and 0.8 inclusive, the evaluator takes the median of three grades. If the assistant keeps the first answer after a retry, its original grade also serves as the final grade. Each question is reported as:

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

A run calls OpenAI and Cohere for every answer, the faithfulness judge for live review, the investigator for flagged answers, and the correctness judge for grading. Runs are paced for a Cohere trial key, and a retry takes a second slot. Live runs, per-question results and a summary are saved under `data/assistant-eval/<timestamp>/`.

### Investigate a user's answer

Submit a question to `rag_assistant` in LangGraph Studio or to the CLI. Each completed live answer includes a run ID, the metric scores and judge reasons, and any automatic diagnosis. Set `RAG_INVESTIGATE_THRESHOLDS` in the project `.env` to a JSON object mapping the metrics you care about to their minimum acceptable scores. The default is `{"faithfulness":0.7,"correctness":0.7}`. The other supported keys are `context_relevancy` and `answer_relevancy`. A score strictly below its threshold triggers one investigation covering all failed metrics for that answer. Two signals from the agent itself also trigger an investigation, even when every metric passes: no verified answer ("I couldn't verify an answer", or citations that failed), and a partial answer whose `Evidence gap:` line says what it could not support. Without a reference, faithfulness is the only judged check, and an answer that says nothing, or says only what it found, contradicts nothing. The investigator decides from the saved searches whether the evidence was within reach (retrieval, with a retry hint) or not published, in which case the refusal stands. If the retry returns no answer while the first attempt had cited findings, the user keeps the first answer. An empty object disables automatic triggers. Live grading and triggered investigations use paid model calls.

**Retry.** When a diagnosis is `retrieval` or `answer_citation`, the investigator also writes a one-sentence `retry_hint` saying where to look, such as the publisher, release or evidence to re-read. The graph then asks the research agent the same question once more with that hint, and reviews the new answer. The result shows the retry's `answer` and `review`, and keeps the original answer, its review and the diagnosis in `first_attempt`. There is at most one retry per question: if the retry fails again, the graph stops. Other diagnoses (`evaluation`, `reranking`, `healthy`, `insufficient_evidence`) never retry. The hint is screened like a question, and it is withheld if it repeats a figure from your reference answer, so the grade stays meaningful. The retry is saved as its own run with `retry_of` and `retry_hint`, and the judge grades it against your original question. The standalone answer and agent evaluations score the initial research run. The paired assistant evaluation includes the review and retry. A retry costs another research run and another round of judging.

Faithfulness can be evaluated against the retrieved evidence. To evaluate correctness, give Studio an optional `reference_answer` or use `--reference-answer` in the CLI. The reference goes to the correctness judge after the research agent answers. Without a reference, the review marks correctness unavailable. Benchmark runs already supply reference answers and use their saved scores for automatic investigations.

Users can flag a passing or ungraded answer. In the `rag_assistant` thread that produced it, submit only a `reason`. For an answer from another thread or a benchmark, add its `run_id`, or select `investigate_answer`, which runs the investigation step on its own. Give the `run_id` plus a `reason`, such as “I asked for the change since October, but the answer compares against November.” The same feedback works from the terminal:

```sh
uv run python -m scripts.rag_assistant.investigator_agent RUN_ID --reason "The answer compares the wrong months."
```

Each live query has its own directory under `data/answer-eval/live/RUN_ID/` (override the parent with `RAG_LIVE_RUN_DIR`). It contains the saved answer, scores, and any diagnoses in `investigations/`. The report records the trigger, observed evidence, possible causes and missing evidence. Repeated identical triggers reuse the saved diagnosis. To investigate a benchmark answer manually, add `--run-dir data/answer-eval/runs/EXPERIMENT`. For older exports from a custom archive, add `--archive PATH`. New runs record the agent's tool calls in order, candidate and selected refs, and the evidence refs shown to each model call. Older runs can still be investigated using the evidence they saved.

## CI and releases

GitHub Actions runs the offline test suite, validates the evaluation scorecard, and builds and smoke-tests the Linux container on branch pushes, pull requests, and version tags. To publish the first release, merge the tested changes into `main`, then tag that commit:

```sh
git switch main
git pull --ff-only
git tag -a v0.1.0 -m "Release v0.1.0"
git push origin v0.1.0
```

Pushing a `vMAJOR.MINOR.PATCH` tag runs CI on the tagged commit. Once the checks pass, the workflow creates a GitHub Release with generated notes, source archives and the evaluation scorecard from that commit. If uploading the scorecard fails, rerunning the failed job resumes the draft. [Workflow](.github/workflows/tests.yml)

## Where things live

| Task | Location |
| --- | --- |
| Choose a source or inspect its publication history | [Source inventory](sources.json) and [collection guide](docs/ingestion.md) |
| Extend a collector or parse evidence | [Source collectors](scripts/ingestion/collectors/), [evidence preparation](scripts/ingestion/evidence.py), and [archive schema](scripts/ingestion/storage.py) |
| Change chunking, the passage export, or embedding | [Indexing](scripts/indexing/) and [indexing guide](docs/indexing.md) |
| Change keyword search, dense retrieval, fusion, or reranking | [Retrieval modules](scripts/retrieval/) |
| Change how editions are tagged with the month they report on | [Source-specific handling](scripts/sources/) and the [indexing guide](docs/indexing.md#reference-months) |
| Change the agent, citation checks, or privacy rules | [Graph wiring](scripts/rag_assistant/research_agent/agent.py), [citation checks](scripts/rag_assistant/research_agent/utils/citations.py), and [security patterns](scripts/security_patterns.py) |
| Change the relevance rubric or answer metrics | [Retrieval evaluation](evals/retrieval.py) and [answer evaluation](evals/answer_quality/) |
| Change or audit the benchmark questions | [Energy and economics benchmark](evals/benchmarks/) |
| Change the agent evaluations' goldens or metrics | [Research agent](evals/agent/research/) and [investigator](evals/agent/investigator/) evaluations |
| Inspect a passage or compare rankings interactively | [Notebooks](notebooks/) and [Python walkthroughs](examples/) |
| Check behavior locally | [Unit tests](tests/) |

The SQLite archive, exported passages, keyword index, vectors, and local evaluation runs live under the gitignored `data/` directory. The [indexing guide](docs/indexing.md) explains chunk boundaries, citation locations, and how to refresh those indexes. Run the test suite with `uv run python -m unittest discover -s tests -t .`. With the tokenizer vocabulary cached, the suite runs offline: [tests/__init__.py](tests/__init__.py) turns tracing off and clears API keys whatever `.env` contains, and a test fails if the suite is started without it.

## Security and tracing

The agent screens questions and retrieved text for common instruction overrides and masks common email, formatted phone, SSN, payment-card, and IPv4 patterns. It checks quotes against both the evidence shown to the model and the original source. These rules are heuristic. Names, free-form addresses, and unfamiliar formats may remain. The evaluation judge routes flagged question–passage pairs to local human review. The agent sends screened question and passage text to Cohere and retains original references for citation checks.

Each agent question emits one JSON summary on stderr, including early exits and provider errors. It covers the research agent only: grading and investigation are not counted in its time or model calls, and feedback on an earlier answer emits none. When LangSmith tracing is configured, the summary is exported even though the graph keeps prompts and evidence out of traces, because it holds only counts. The `run_id` matches the returned answer and the optional LangSmith summary. Fields cover outcome, elapsed time, model-call time, completed BM25 and vector search timings, retrieval attempts, citation repairs, and provider-reported answer-model input and output tokens. Compare `calls_with_usage` with `model_calls` to identify incomplete token totals. Summaries contain no questions, answers, passage text, tool arguments, or exception messages. To keep a CLI run’s summaries and other stderr diagnostics, append `2>>data/agent-runs.log` to the command. The implementation draws on the course’s [structured monitoring example](https://github.com/pdichone/production-course-main-code/blob/main/monitoring.py).

The retrieval evaluation notebook saves per-configuration scorecards alongside its rankings. Each method has its own latency, embedding input tokens, and Cohere billed search units. These measurements cover successful collection stages and are reused with the rankings. Failed attempts can incur additional charges. Missing measurements on older runs stay empty. Judge usage is recorded separately for saved grades.

The security module adapts Paulo Dichone’s course code with permission. [Original security patterns](https://github.com/pdichone/production-course-main-code/blob/main/security_patterns.py)
