# RAG Research Assistant

[![Tests and releases](https://github.com/Karim-mans/RAG-Research-Assistant/actions/workflows/tests.yml/badge.svg)](https://github.com/Karim-mans/RAG-Research-Assistant/actions/workflows/tests.yml)

A research assistant that answers questions about energy and economic statistics from official publishers (EIA, BLS, ONS, the Federal Reserve, the Bank of England, Ofgem and Clean Energy Wire), with every claim tied to an exact quote from the source. It combines hybrid search and reranking with a LangGraph agent. A second agent investigates answers that fail review and can send the question back for one better-informed retry. The project includes its own 80-question benchmark and evaluates retrieval, answers, agent actions and the whole loop.

**Example.** A real answer from the evaluation run, with its two citations: one to the bulletin text and one to a row of a table extracted from the PDF.

> **Q: In the BLS March 2026 CPI table, how can food prices be flat and also up 2.7%?**
>
> There's no contradiction: in March 2026, the U.S. CPI food index was unchanged from February (the month-to-month change, seasonally adjusted). [P2171.page-3.1]
> The 2.7% figure is food prices' increase over the 12 months from March 2025 to March 2026 (unadjusted), not the change during March alone. [P2171.page-10-table-1.2]
>
> [P2171.page-3.1] Consumer Price Index — March 2026 · 2026-04-10 · PDF p. 3
> [P2171.page-10-table-1.2] Consumer Price Index — March 2026 · 2026-04-10 · PDF p. 10, detected table 1, row 4

## Highlights

- **Grounded answers.** Every claim carries a quote that is checked word for word against the saved source before the answer is returned. An answer the evidence cannot support says what is missing instead of guessing.
- **Hybrid retrieval.** BM25 and dense vectors over about 218,000 passages, fused with reciprocal rank fusion (RRF) and reranked by Cohere. Search filters by publisher, publication date and the month an edition reports on.
- **Tables as evidence.** Tables are extracted from PDFs (Docling) and indexed as their own passages, so a figure can be cited from the table row it appears in.
- **An agent that checks itself.** Each answer is reviewed. A failed or partial answer goes to an investigator agent that reads the saved run, searches the archive and diagnoses the failing stage (retrieval, reranking, citation or evaluation). It can send the question back for one retry with a hint.
- **Measured, not assumed.** A benchmark split into development, validation and a held-out release set. Retrieval metrics (nDCG, Hit@5, fact coverage), answer correctness with a calibrated judge rubric, agent-action metrics, and a paired evaluation that shows what the review loop rescues or breaks.
- **Built like a service.** Versioned archive with schema migrations, an offline test suite of 161 tests, GitHub Actions CI with a container smoke test and tagged releases, Docker Compose, LangGraph Studio, privacy screening of everything sent to model providers, and per-run monitoring summaries.

## Architecture

Ingestion and indexing run offline. Questions run through one LangGraph graph, the same in the CLI and in LangGraph Studio.

```mermaid
flowchart LR
    subgraph offline["Offline: collect and index"]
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
| Research agent | Tool-calling loop (search, read context, read workbook cells, finish) with at most four retrieval steps and quote verification | [research_agent/](scripts/rag_assistant/research_agent/) |
| Review and investigation | Judges the answer, investigates failures and refusals, retries once | [graph.py](scripts/rag_assistant/graph.py), [investigator_agent/](scripts/rag_assistant/investigator_agent/) |
| Evaluation | Benchmark, retrieval, answer, agent and paired whole-assistant evaluations | [evals/](evals/) |

## Results

Correctness is graded by an AI judge (rubric v3, pass mark 0.7) against reference answers written for this benchmark. The assistant itself never sees the references. Each split was run through the whole assistant: research, review, and investigation with one retry when review flags the answer.

| Split | Questions | First answer passes | Final answer passes |
| --- | --- | --- | --- |
| **Release** (held out, 3 passes) | 20 | 17.7 (17, 17, 19) | **18.3** (18, 18, 19) |
| Validation | 20 | 13 | **15** |
| Development | 40 | 30 | **32** |

On the release split, 55 of 60 final answers pass (92%). Fifteen questions passed in every pass, and the other five failed once each, so no question fails consistently. The review loop rescued 6 failing answers across the splits and made none worse. The validation result includes a quote-matching fix that was found by examining validation failures, so only the release split is fully held out.

Retrieval on the 32 fully judged development questions (top five passages):

| Method | nDCG@5 | Hit@5 | Required facts covered |
| --- | --- | --- | --- |
| BM25 | 0.318 | 0.47 | 33% |
| Dense | 0.285 | 0.31 | 21% |
| RRF (BM25 + dense) | 0.359 | 0.63 | 41% |
| **RRF + Cohere rerank** | **0.600** | **0.75** | **56%** |

Per-question outcomes, Git revisions, models and rubric versions are in the [scorecard](docs/evaluation-results.json). How each evaluation works, and how to rerun it, is in the [evaluation guide](docs/evaluation.md).

**How to read these numbers.** The questions were written for this archive and the judge is a model, so they are not directly comparable with public benchmarks. Answers vary from run to run (one question scored 0.3 in one pass and 1.0 in another), so the release split was run three times rather than once. Resampling its 20 questions gives a 95% interval of roughly 85–97% for the release pass rate. For context, the CRAG benchmark reported that the best industry RAG systems answered about 63% of its questions without hallucination.

## Engineering decisions

- **Rerank a wide pool.** Cohere reranks 40 fused candidates rather than the top five. It raises nDCG@5 from 0.36 to 0.60 and the share of required facts in the top five from 41% to 56%.
- **Filters, not special cases.** An earlier version had custom readers for particular releases, including one that always returned a bulletin's first passage. They were replaced by metadata filters (publisher, publication date, the month an edition reports on) on the same hybrid search. That fixed questions the readers could not answer and removed every hardcoded publication name.
- **Measure before optimizing.** Filtered vector queries took 3.5–8 seconds because Chroma scans metadata for a `where` filter. Restricting by passage ID instead brought them under a second.
- **Stable evidence IDs.** Passage IDs and content hashes are part of the benchmark, so adding 46,575 table passages was done without changing any existing passage. Exports were verified byte-identical on a copy of the archive before the live migration, and only the new passages were embedded (about $0.17).
- **Check quotes strictly, but fairly.** Quotes must match the source word for word, yet text extracted from web pages keeps stray spaces before punctuation ("Administration , declined"), so correct quotes were rejected and whole answers discarded. Comparing quotes regardless of spacing and typography cut citation failures on the validation split from 6 to 1 and raised it from 12/20 to 15/20.
- **Investigate refusals, not just wrong answers.** Without a reference answer, a refusal looks faithful. The graph also investigates answers with no verified claims or a stated evidence gap. If a retry returns no answer, the user keeps the first one, and the evaluation reports any retry that lowers a score.
- **Honest evaluation.** The release split was held out during development and run only at the end, three times on the final code; nothing was changed in response to its results. The correctness rubric was calibrated against 30 grades from two independent AI reviewers; human grades are still to come.
- **Privacy by default.** Questions and passages are screened for prompt-injection phrases and personal data before they reach OpenAI or Cohere, and DeepEval runs locally.

## Limitations and next steps

- **Partial answers.** Most remaining failures had the evidence but missed one required part of a multi-part question. An experimental pre-answer coverage check exists and is off by default.
- **Table rows crowd dense search.** Adding 46,575 single-row table passages lowered dense Hit@5 from 0.46 to 0.29 on the questions judged both before and after; reranking absorbs almost all of it (0.79 to 0.75). Monthly and quarterly releases also repeat the same tables across editions. Giving each table passage its table title and edition as context is the next retrieval step.
- **Evaluation scale.** 80 self-written questions and an AI judge are enough to catch regressions, but not to make fine-grained claims. Human grades on a held-out sample would strengthen them.

## Tech stack

Python 3.12 · uv · LangGraph and LangChain · OpenAI (answers, judge and embeddings) · Cohere Rerank · ChromaDB · BM25S · Docling (PDF tables) · SQLite · DeepEval · LangSmith (optional tracing) · Docker · GitHub Actions

## Quick start

```sh
uv sync --locked                                     # Python 3.12 and locked dependencies
uv run python -m unittest discover -s tests -t .     # offline test suite, no API keys needed
```

Keyword search works offline on a small collection. The agent needs `OPENAI_API_KEY` and `COHERE_API_KEY` in `.env`.

```sh
uv run python -m scripts.ingestion eia_news --since 2026-11-13 --until 2026-11-19
uv run python -m scripts.indexing                    # export passages and embed them
uv run python -m scripts.indexing --build-keywords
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

## Acknowledgements

The security screening adapts Paulo Dichone's [production course code](https://github.com/pdichone/production-course-main-code) with permission, and the monitoring summaries draw on the same course's example.
