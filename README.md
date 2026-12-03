# RAG Research Assistant

[![Tests and releases](https://github.com/Karim-mans/RAG-Research-Assistant/actions/workflows/tests.yml/badge.svg)](https://github.com/Karim-mans/RAG-Research-Assistant/actions/workflows/tests.yml)

RAG Research Assistant answers questions about energy and economic statistics using releases from EIA, BLS, ONS, the Federal Reserve, the Bank of England and Ofgem, alongside reporting from Clean Energy Wire. A LangGraph agent searches the archive, reranks the evidence and cites its sources. When review flags an answer, or a user explains what it missed, an investigator can direct one retry. An 80-question benchmark measures how often that process improves the final answer.

This answer comes from an evaluation run. One citation points to the bulletin text, the other to a row of a table extracted from the PDF.

> **Q: In the BLS March 2026 CPI table, how can food prices be flat and also up 2.7%?**
>
> There's no contradiction: in March 2026, the U.S. CPI food index was unchanged from February (the month-to-month change, seasonally adjusted). [P2171.page-3.1]
> The 2.7% figure is food prices' increase over the 12 months from March 2025 to March 2026 (unadjusted), not the change during March alone. [P2171.page-10-table-1.2]
>
> [P2171.page-3.1] [Consumer Price Index — March 2026](https://www.bls.gov/news.release/archives/cpi_04102026.htm) · PDF p. 3
>
> [P2171.page-10-table-1.2] [Table row in the same release](https://www.bls.gov/news.release/archives/cpi_04102026.htm) · PDF p. 10, detected table 1, row 4

## Highlights

- Every quote is checked word for word against the saved source before the answer is returned. When the evidence falls short, the answer says what is missing.
- Search combines BM25 and dense vectors over about 218,000 passages, fuses them with reciprocal rank fusion (RRF) and reranks the results with Cohere. It can filter by publisher, publication date and the month an edition reports on.
- Tables extracted from PDFs with Docling are indexed as passages of their own, so a figure can be cited from its table row.
- Five evaluations cover retrieval, answer quality, each agent's actions and the whole assistant, including whether a retry helps or hurts. See [Evaluation](#evaluation).
- The versioned archive has schema migrations. GitHub Actions runs the offline tests and starts the Docker container before publishing a tagged release with its evaluation scorecard.

## Architecture

Collection and indexing run before a question arrives. The CLI and LangGraph Studio use the same graph at query time.

```mermaid
flowchart LR
    subgraph offline["Collect and index"]
        P["Publishers<br/>EIA · BLS · ONS · Fed<br/>BoE · Ofgem · CLEW"] --> C["Collectors<br/>one per source"]
        C --> A[("SQLite archive<br/>versioned snapshots,<br/>files, PDF table rows")]
        A --> E["Export<br/>chunk into passages,<br/>tag edition months"]
        E --> K[("BM25 index")]
        E --> V[("Chroma vectors<br/>text-embedding-3-small")]
    end

    subgraph online["Per question"]
        Q(["Question"]) --> R
        subgraph R["Research agent"]
            D{"decide"} --> S["search"]
            D --> RD["read context<br/>or workbook cells"]
            D --> F["finish:<br/>verify every quote"]
            S --> D
            RD --> D
        end
        S --> H["Hybrid search<br/>BM25 + vectors → RRF<br/>→ Cohere rerank"]
        F --> RV["Review<br/>faithfulness judge,<br/>refusals, stated gaps"]
        RV -->|passes| OUT(["Cited answer"])
        RV -->|flagged| I["Investigator agent<br/>reads the run,<br/>searches the archive"]
        I -->|retrieval or citation fault| RT["One retry<br/>with a hint"]
        RT --> R
        I -->|no fixable fault| OUT
    end

    K --> H
    V --> H
```

| Stage | What happens | Code |
| --- | --- | --- |
| Ingestion | Collectors fetch each publisher's releases, files and PDFs into a versioned SQLite archive; PDF tables are extracted during ingestion | [scripts/ingestion/](scripts/ingestion/) |
| Indexing | The archive is exported as passages with stable IDs; BM25 and Chroma are built from the same corpus | [scripts/indexing/](scripts/indexing/) |
| Retrieval | Keyword and dense search, RRF fusion and Cohere reranking, with publisher, date and reference-month filters | [scripts/retrieval/](scripts/retrieval/) |
| Research agent | Each attempt has four retrieval steps, with one extra unfiltered search allowed after filtered searches find too little. The agent can repair citations once. | [research_agent/](scripts/rag_assistant/research_agent/) |
| Review and investigation | Judges the answer, investigates failures and refusals, retries once | [graph.py](scripts/rag_assistant/graph.py), [investigator_agent/](scripts/rag_assistant/investigator_agent/) |
| Evaluation | Benchmark, retrieval, answer, agent and paired whole-assistant evaluations | [evals/](evals/) |

Optional LangSmith traces carry run metadata, stage timings, token counts and rerank usage. The monitoring code excludes prompt and passage text from those traces. OpenAI receives content for embeddings, answers and grading, and Cohere receives candidate passages for reranking. [Monitoring](scripts/monitoring.py)

## Engineering decisions

- The research agent is a hand-written LangGraph state machine. The model picks tools and arguments, and the graph sets the rules (search first, four retrieval steps, then finish), so each run's cost and length are predictable. [nodes.py](scripts/rag_assistant/research_agent/utils/nodes.py)
- Citations are checked in code. The agent returns structured claims with exact quotes, and the answer is built only from claims whose quotes match the source word for word. The agent gets one repair; if that fails too, the run ends as a citation failure and shows no answer. [citations.py](scripts/rag_assistant/research_agent/utils/citations.py)
- A second agent diagnoses failures. The investigator reads the saved run, names the failing stage and can search the whole archive to tell a document the archive lacks from one the agent missed. Only retrieval and citation faults get a retry, and a hint that copies a figure from the reference answer is withheld. [investigator_agent/](scripts/rag_assistant/investigator_agent/)
- Reranking is the biggest retrieval gain. Sending 40 fused passages to Cohere raised nDCG@5 from 0.36 to 0.60 on 32 development questions.
- One search path with metadata filters (publisher, date, reference month) replaced custom per-release readers and every hardcoded publication name. Filtering Chroma by passage ID cut filtered queries from 3.5 to 8 seconds to under one.
- Passage IDs are stable, so 46,575 table passages were added without changing any existing passage or re-embedding the corpus.
- Everything sent to a model is screened for personal data and prompt-injection text. [security_patterns.py](scripts/security_patterns.py)

## Evaluation

Five evaluations check different parts of the system. DeepEval runs them locally, and an OpenAI model is the judge where one is needed.

| Evaluation | What it checks | Size | Latest result |
| --- | --- | --- | --- |
| Whole assistant | The final answer after research, review and any retry | 80 questions in three splits | 55 of 60 release answers passed over three runs |
| Retrieval | Whether search puts the needed passages in the top five | 32 fully judged questions | Reranked nDCG@5 0.600, Hit@5 0.75 |
| Answer quality | Relevancy, faithfulness, context relevancy and correctness of saved answers | 40 development answers | Correctness passed 32 of 40 |
| Research agent | Tool choice, arguments, steps, repeated searches and task completion | 11 questions, 7 metrics | See [Agent actions](#agent-actions) |
| Investigator | Whether it finds the labelled cause of a failed answer | 13 saved runs, 7 metrics | Stage right in 13 of 13 |

How each evaluation works, and how to rerun it, is in the [evaluation guide](docs/evaluation.md). Per-question outcomes, Git revisions, models and rubric versions for the whole-assistant and retrieval results are in the [scorecard](docs/evaluation-results.json).

### Whole assistant

The [benchmark](evals/benchmarks/README.md) has 80 questions, covering trend analysis, comparisons across documents and questions with partial or missing evidence. They are split into development (40), validation (20) and release (20), and the release split was frozen before the final runs. The assistant receives only the question. After research, review and any retry, an AI judge grades correctness against the reference answer using rubric v3 and a pass mark of 0.7. Both the first and the final answer are graded, so the evaluation shows what the retry changed.

| Split | Questions | First answer passes | Final answer passes |
| --- | --- | --- | --- |
| Release (three runs of the same questions) | 20 | 17, 17, 19 | 18, 18, 19 |
| Validation | 20 | 13 | 15 |
| Development | 40 | 30 | 32 |

Across the 60 release answers, **53 first answers and 55 final answers passed**. Review flagged five of the seven failing first answers and 12 passing answers. Six got a retry and two recovered. Fifteen of the 20 questions passed all three times. Resampling the 20 release questions gives a 95% interval of roughly 85 to 97% for the pass rate.

One question asked whether October 2026 was historical in both the October and November EIA outlooks. The investigator pointed the retry to cell `Dates!A7` in each workbook. The revised answer compared the two historical cutoffs and its correctness score rose from 0.0 to 1.0. [Case in the scorecard](docs/evaluation-results.json)

Median elapsed time across those 60 runs was 34.8 seconds, with a 90th percentile of about 84 seconds. The six runs with a retry had a median of 89.1 seconds. These times cover the graph and any benchmark pacing during a retry; grading against the reference happens afterwards.

### Retrieval

A judge grades each pooled passage for relevance and for which of the question's required facts it contains. Results on the 32 fully judged development questions (top five passages):

| Method | nDCG@5 | Hit@5 | Capped recall@5 | Required facts covered |
| --- | --- | --- | --- | --- |
| BM25 | 0.318 | 0.47 | 0.29 | 33% |
| Dense | 0.285 | 0.31 | 0.16 | 21% |
| RRF (BM25 + dense) | 0.359 | 0.63 | 0.32 | 41% |
| **RRF + Cohere rerank** | **0.600** | **0.75** | **0.50** | **56%** |

Capped recall@5 counts the passages in the top five that support a required fact, divided by five or by the number of supporting passages in the judged pool, whichever is smaller. Monthly releases repeat the same figures, so most questions have more than five supporting passages and plain recall@5 could not reach 1 even for a perfect top five.

### Agent actions

These two evaluations score each agent's actions from the tool calls DeepEval records during the run. Both last ran on 2026-11-27, before reference-month search replaced the edition readers.

The research agent runs on 11 development questions whose goldens list the searches a well-behaved agent makes. In the latest run, it passed loop detection and reworded-repeat detection on all 11, argument correctness on 10, task completion and answer correctness on 9, tool correctness on 6 and step efficiency on 4. Tool correctness compares the publisher and months exactly with the golden, so a different route that still finds the evidence counts as a miss.

The investigator runs on 13 saved runs with a labelled cause: 7 real failures and 6 copies of a correct run broken on purpose (a judge error, a misstated figure, a search of the wrong publisher, evidence ranked below the cut-off, a justified refusal and one left intact). In all 13 it named the right stage, cited the decisive evidence, mentioned only IDs it had actually seen and gave retry hints that leaked no expected figure. It described the right cause in 12, and step efficiency passed in only 3.

### Judge calibration

The correctness rubric separates what the question asks for from optional detail in the reference, and an answer that misses or hedges a required part scores below the pass mark. Against 30 grades checked by two AI reviewers, rubric v1 agreed on 27, v2 on 28 and v3 on all 30. The v3 wording was adjusted once on those same 30, so that last figure is in-sample. When the whole-assistant evaluator's first grade falls between 0.6 and 0.8 inclusive, it takes the median of three grades.

## Limitations and next steps

- Most remaining failures had the evidence but missed one required part of a multi-part question. An experimental coverage check, run before the agent answers, exists but is off by default.
- The research agent, the investigator and every judge use the same OpenAI model, gpt-6-luna. A stronger reasoning model has not been tried; it may cover multi-part questions better, and the whole-assistant evaluation can measure the change per question. A judge from a different model family would also remove the risk of a model grading its own answers too kindly.
- Table rows crowd dense search. Adding 46,575 single-row table passages lowered dense Hit@5 from 0.46 to 0.29 on the questions judged both before and after, and reranking absorbs almost all of it (0.79 to 0.75). Monthly and quarterly releases also repeat the same tables across editions. The next retrieval step is to give each table passage its table title and edition as context.
- The agent evaluations need calibrating. Step efficiency fails most runs of both agents, and the judged metrics have not been checked against human grades. Both should be rerun on the current code.
- Eighty self-written questions and an AI judge are enough to catch regressions, but not to make fine-grained claims. Human grades on a held-out sample would strengthen them.

## Tech stack

Python 3.12 · uv · LangGraph and LangChain · OpenAI (answers, judge and embeddings) · Cohere Rerank · ChromaDB · BM25S · Docling (PDF tables) · SQLite · DeepEval · LangSmith (optional tracing) · Docker · GitHub Actions

## Quick start

```sh
uv sync --locked                                     # Python 3.12 and locked dependencies
uv run python -m unittest discover -s tests -t .     # offline test suite, no API keys needed
```

To try keyword search without API keys, collect a small sample and build its index. Collection and the initial tokenizer download need internet access.

```sh
uv run python -m scripts.ingestion eia_news --since 2026-11-13 --until 2026-11-19
uv run python -m scripts.indexing --export-passages
uv run python -m scripts.indexing --build-keywords
uv run python -m scripts.indexing --query "natural gas storage" --keyword-only -k 3
```

To ask the full assistant, set `OPENAI_API_KEY` and `COHERE_API_KEY` in `.env`, then embed the sample and ask a question.

```sh
uv run python -m scripts.indexing
uv run python -m scripts.rag_assistant "How much working gas was in storage at the end of the 2026 injection season?"
```

Or run the server with Docker and open LangGraph Studio:

```sh
docker compose up --build --wait
```

The [usage guide](docs/usage.md) covers the CLI, Docker, Studio, investigating an answer, CI and releases, security screening and monitoring.

## Repository layout

| Path | Contents |
| --- | --- |
| [scripts/ingestion/](scripts/ingestion/) | Collectors, archive schema and migrations, PDF table extraction ([guide](docs/ingestion.md)) |
| [scripts/indexing/](scripts/indexing/) | Passage export, chunking, embedding ([guide](docs/indexing.md)) |
| [scripts/retrieval/](scripts/retrieval/) | BM25, dense search, fusion, hybrid search, reranking |
| [scripts/sources/](scripts/sources/) | Source-specific indexing rules (CPI edition months) |
| [scripts/rag_assistant/](scripts/rag_assistant/) | The graph, the research agent and the investigator agent |
| [evals/](evals/) | Benchmark, retrieval, answer, agent and whole-assistant evaluations ([guide](docs/evaluation.md)) |
| [tests/](tests/) | Offline unit tests |
| [notebooks/](notebooks/), [examples/](examples/) | Retrieval evaluation notebook and walkthroughs |

The archive, indexes and evaluation runs live in the gitignored `data/` directory.
