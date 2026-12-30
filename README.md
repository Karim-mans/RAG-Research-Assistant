# RAG Research Assistant

[![Tests and releases](https://github.com/Karim-mans/RAG-Research-Assistant/actions/workflows/tests.yml/badge.svg)](https://github.com/Karim-mans/RAG-Research-Assistant/actions/workflows/tests.yml)

RAG Research Assistant answers questions about energy and economic statistics using releases from EIA, BLS, ONS, the Federal Reserve, the Bank of England and Ofgem, alongside reporting from Clean Energy Wire. A LangGraph agent searches the archive, reranks the evidence and cites its sources. When review flags an answer, or a user explains what it missed, an investigator can direct one retry. An 80-question benchmark grades the answer before and after that retry, so it shows what the retry changed.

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

- Every quote is checked word for word against the saved source before the answer is returned, and the numbers, units and dates in each statement are looked for in the source it cites; a statement that fails is left out. The reasoning is not checked. When the evidence falls short, the answer says what is missing.
- Search combines BM25 and dense vectors over about 218,000 passages, fuses them with reciprocal rank fusion (RRF) and reranks the results with Cohere. It can filter by publisher, publication date and the month an edition reports on, or the month of a Bank of England or Federal Reserve meeting. The agent's first search can list up to three parts of a question, each searched and reranked on its own query.
- Tables extracted from PDFs with Docling are indexed as passages of their own, so a figure can be cited from its table row. EIA news passages carry a short model-written summary of their document that search and the reranker read; the answer model and the quote check do not see it.
- Evaluations cover retrieval, answer quality, each agent's actions and the whole assistant, including whether a retry helps or hurts. See [Evaluation](#evaluation).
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
            D{"decide"} --> S["search<br/>(up to 3 parts)"]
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
| Retrieval | Keyword and dense search, RRF fusion and Cohere reranking, with publisher, date and reference-month filters. A search keeps five passages, at most two per document unless it names months | [scripts/retrieval/](scripts/retrieval/) |
| Research agent | Each attempt has four retrieval steps, with one extra unfiltered search allowed after filtered searches find too little. The agent can repair citations once. | [research_agent/](scripts/rag_assistant/research_agent/) |
| Review and investigation | Judges the answer, investigates failures and refusals, retries once | [graph.py](scripts/rag_assistant/graph.py), [investigator_agent/](scripts/rag_assistant/investigator_agent/) |
| Evaluation | Benchmark, retrieval, answer, agent and paired whole-assistant evaluations | [api/](api/), [web/](web/) | The public site: a FastAPI service and a React and TypeScript page ([guide](docs/usage.md#run-the-web-page-and-its-api), [design system](docs/design-system.md)) |
| [evals/](evals/) |

Optional LangSmith traces carry run metadata, stage timings, token counts and rerank usage. The monitoring code excludes prompt and passage text from those traces. OpenAI receives content for embeddings, answers and grading, and Cohere receives each question or search with its candidate passages for reranking. [Monitoring](scripts/monitoring.py)

## Engineering decisions

- The research agent is a hand-written LangGraph state machine. The model picks tools and arguments, and the graph sets the rules (search first, four retrieval steps, then finish), so each run's cost and length are predictable. [nodes.py](scripts/rag_assistant/research_agent/utils/nodes.py)
- Citations are checked in code. The agent returns structured claims with exact quotes, and the answer is built only from claims whose quotes match the source word for word. The agent gets one repair; if that fails too, the run ends as a citation failure and shows no answer. A claim whose quote is real but whose own numbers, units or dates are not in the source it cites is left out, and the page says how many were; short forms such as "3Q26" are read as the period they name ([wording.py](scripts/rag_assistant/research_agent/utils/wording.py)). An answer that states a gap says what is missing and why the evidence cannot settle it. [citations.py](scripts/rag_assistant/research_agent/utils/citations.py)
- A second agent diagnoses failures. The investigator reads the saved run, names the failing stage and can search the whole archive to tell a document the archive lacks from one the agent missed. Only retrieval and citation faults get a retry, and a hint that copies a figure from the reference answer is withheld. [investigator_agent/](scripts/rag_assistant/investigator_agent/)
- Cohere reranks the 40 fused candidates of each search. On the development questions, reranked top fives score nDCG@5 0.660 against 0.442 for RRF alone (see [Retrieval](#retrieval)).
- A search keeps five passages and at most two from any one document, so one long document cannot fill the results. A search that names months is exempt, because it already names its documents and keeps each month's best passage plus that edition's opening passage.
- The publisher in the search tool is a fixed list with a description of each source, and a Bank of England or Federal Reserve document is tagged with the month of its meeting, so a month search reaches the right statement, minutes or summary.
- One search path with metadata filters (publisher, date, reference month) replaced custom per-release readers and every hardcoded publication name. Filtering Chroma by passage ID cut filtered queries from 3.5 to 8 seconds to under one.
- Passage IDs are stable, so 46,575 table passages were added without changing any existing passage or re-embedding the corpus.
- Everything sent to a model is screened for personal data and prompt-injection text. [security_patterns.py](scripts/security_patterns.py)

## Evaluation

Two evaluations have results for this version: the whole assistant and retrieval. DeepEval runs them locally, and an OpenAI model is the judge. The answer model and the judge are the same model, `gpt-6-luna`, and no result below has human grades.

| Evaluation | What it checks | Size | Latest result |
| --- | --- | --- | --- |
| Whole assistant | The final answer after research, review and any retry | 80 questions in three splits | Release split, three repeats of 20 questions: 51 of 60 final answers passed |
| Retrieval | Whether search puts the needed passages in the top five | 36 fully judged development questions | Reranked top five: nDCG@5 0.660, Hit@5 0.833 |

How each evaluation works, and how to rerun it, is in the [evaluation guide](docs/evaluation.md), which also covers the answer-quality, research-agent and investigator evaluations. Those three have not been run on this version, so no results are shown for them. Per-question outcomes, Git revisions, models and rubric versions for the whole-assistant and retrieval results are in the [scorecard](docs/evaluation-results.json).

### Whole assistant

The [benchmark](evals/benchmarks/README.md) has 80 questions, covering trend analysis, comparisons across documents and questions with partial or missing evidence. They are split into development (40), validation (20) and release (20). The assistant receives only the question. After research, review and any retry, an AI judge grades correctness against the reference answer using rubric v3 and a pass mark of 0.7. Both the first and the final answer are graded, so the evaluation shows what the retry changed. The judge is the same model as the answer model.

The release split was not used for tuning. Validation is not fully held out, because one fix came from reading its traces. Development questions were used to tune the system, so no development score is reported.

| Split (commit 6f8ca41) | Questions | Repeats | First answer passes | Final answer passes |
| --- | --- | --- | --- | --- |
| Release | 20 | 3 | 18, 15, 15 | 18, 16, 17 |
| Validation | 20 | 2 | 15, 15 | 15, 15 |

On the release split, **48 of 60 first answers and 51 of 60 final answers passed**, with no errors. Resampling the 20 questions gives a 95% interval of about 78 to 92% for the final pass rate; that interval does not include the judge's own error. Eleven questions passed in every repeat, none failed in every repeat and nine failed at least once, so one run is a noisy measure of any single question. Review flagged 9 of the 12 failing first answers and 16 passing ones. Eleven answers were retried; three failing answers then passed and none got worse. Each failing final answer is labelled from the passages the model saw. Three had a required fact that never reached the model (retrieval), three had only the figures of a fact in the context (check) and three had every fact in the context and still failed (answer).

On the validation split, 30 of 40 answers passed in both the first and final grading. Two questions failed in both repeats and six passed once. Its 10 failing final answers were 6 retrieval, 1 check and 3 answer failures.

One release question asked whether October 2026 was on the same side of the historical cutoff in the October and November EIA outlook workbooks. In one repeat the first answer failed. The investigator pointed the retry to the `Dates!A1:D1` and `Dates!A7:D7` cells of each workbook, and the retried answer scored 1.0 against 0.0 for the first. [Case in the scorecard](docs/evaluation-results.json)

Across the 60 release runs, the median recorded time per question was **62.9 seconds** and the 90th percentile about **139 seconds**. The 11 runs with a retry had a median of **138.6 seconds**. These times cover the graph and any retry; grading against the reference happens afterwards.

### Retrieval

A judge grades each pooled passage for relevance and for which of the question's required facts it contains. All grades come from the LLM judge. The results below are on the 36 of 37 development questions that were fully judged (one has a passage still ungraded) and cover 72 required facts. These are the questions the retrieval changes were tuned on, so they say nothing about unseen questions. The index has 217,960 passages. Top five passages of one unfiltered search:

| Method | nDCG@5 | Hit@5 | Capped recall@5 | Required facts covered | All facts of a question |
| --- | --- | --- | --- | --- | --- |
| BM25 | 0.389 | 0.556 | 0.338 | 0.400 (25 of 72) | 0.222 |
| Dense | 0.417 | 0.500 | 0.290 | 0.347 (20 of 72) | 0.194 |
| RRF (BM25 + dense) | 0.442 | 0.667 | 0.392 | 0.495 (30 of 72) | 0.306 |
| **RRF + Cohere rerank** | **0.660** | **0.833** | **0.532** | **0.623 (43 of 72)** | **0.389** |

Capped recall@5 counts the passages in the top five that support a required fact, divided by five or by the number of supporting passages in the judged pool, whichever is smaller. Monthly releases repeat the same figures, so most questions have more than five supporting passages and plain recall@5 could not reach 1 even for a perfect top five. Required facts covered is a mean over questions; the count in brackets pools the facts of all 36 questions.

The agent does not run one unfiltered search. It runs one search per part of a question, publisher and month. The evaluation runs the searches that a well-behaved agent would make for each question ([searches.py](evals/benchmarks/searches.py), written from the question alone) through the agent's own search code and pools the passages they return. As in the agent, each part of a multi-part question is ranked on its own query. The pool is compared with a single reranked search cut to the same number of passages:

| Passages read | Searches | Hit | Required facts covered | All facts of a question |
| --- | --- | --- | --- | --- |
| Planned searches (8.3 passages on average) | 1.7 per question | 0.972 | 0.898 (64 of 72) | 0.833 |
| One reranked search, same number of passages | 1 | 0.861 | 0.722 (51 of 72) | 0.583 |

The planned searches read more of the archive than one search does, and they are the searches written for these questions, not the searches the agent chose in a run. The agent's own searches are scored through the whole-assistant evaluation.

### Judge

The correctness rubric separates what the question asks for from optional detail in the reference, and an answer that misses or hedges a required part scores below the pass mark. When a first grade falls between 0.6 and 0.8 inclusive, the evaluator takes the median of three grades. No human has graded any answer.

## Limitations and next steps

- The judge and the answer model are the same model, and no answer has a human grade. A judge from a different model family, or human grades on a sample, would show whether the judge is too kind.
- Results are small samples. The release result is 20 questions repeated three times, and its interval comes from resampling those 20 questions. Nine of them failed at least once, so a single run says little about any one question.
- The retrieval figures are on development questions, which the retrieval changes were tuned on, and every grade there is from the LLM judge. Even the planned searches missed 8 of the 72 required facts.
- Failures of the release runs are split evenly between retrieval, a fact present only as figures in the context, and answers that had every fact. A pre-answer coverage check, which reviewed each draft against the question's parts, was tried and removed because a development comparison showed no gain.
- The research agent, the investigator and every judge use the same OpenAI model, gpt-6-luna. A stronger reasoning model has not been tried.
- The research-agent and investigator evaluations need calibrating before they are run on this version: their judged metrics have not been checked against human grades.
- Eighty self-written questions and an AI judge are enough to catch regressions, but not to make fine-grained claims.

## Use it from your AI assistant

The archive is also a search-only MCP server, so an assistant that supports remote MCP servers (Claude, Claude Code, VS Code with Copilot, ChatGPT and others) can search the same releases and quote them. No model runs on the server: the assistant sends a search, gets back passages quoted from the publishers' releases with their source link, licence and credit line, and writes the answer itself. The site's MCP server page gives the setup steps for Claude, Claude Code and VS Code.

- **Address:** the site's address followed by `/mcp` (Streamable HTTP, no account or key). For Claude Code: `claude mcp add --transport http energy-releases https://<site>/mcp`.
- **Tools:** `search_archive` (one search, optionally narrowed to a publisher and to the editions reporting on given months), `list_publishers` (each publisher's coverage, latest release and credit line) and `read_around_passage` (the paragraphs around a returned passage, or the whole table a table row comes from).
- **Limits:** 10 calls a minute and 100 a day per caller, counted apart from the site's questions, and the site's daily spending cap. A refused call returns a note, not an error. Queries are length-capped, screened for instructions and stripped of personal data before they reach the embedding and rerank services; calls are logged without the search text.
- **Sources:** only the public index is searched, so Bank of England material is never served. Each publisher's licence and terms are on the site's Sources page and in `sources.json`.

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

The [usage guide](docs/usage.md) covers the CLI, Docker, Studio, the web page and its API, investigating an answer, CI and releases, security screening and monitoring.

## Repository layout

| Path | Contents |
| --- | --- |
| [scripts/ingestion/](scripts/ingestion/) | Collectors, archive schema and migrations, PDF table extraction ([guide](docs/ingestion.md)) |
| [scripts/indexing/](scripts/indexing/) | Passage export, chunking, embedding ([guide](docs/indexing.md)) |
| [scripts/retrieval/](scripts/retrieval/) | BM25, dense search, fusion, hybrid search, reranking |
| [scripts/sources/](scripts/sources/) | Source-specific rules (CPI edition months, news topics and regions) |
| [scripts/rag_assistant/](scripts/rag_assistant/) | The graph, the research agent and the investigator agent |
| [evals/](evals/) | Benchmark, retrieval, answer, agent and whole-assistant evaluations ([guide](docs/evaluation.md)) |
| [tests/](tests/) | Offline unit tests |
| [notebooks/](notebooks/), [examples/](examples/) | Retrieval evaluation notebook and walkthroughs |

The archive, indexes and evaluation runs live in the gitignored `data/` directory.
