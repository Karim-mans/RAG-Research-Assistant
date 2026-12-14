# Using the assistant

How to run the assistant from the terminal, in Docker and in LangGraph Studio, how live answers are reviewed and investigated, and how CI, security screening and tracing work. For an overview, see the [README](../README.md).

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

`uv run python -m scripts.indexing --build-public` then builds the public index beside the full one (no paid calls; see [indexing](indexing.md#the-public-index)), which the evals answer from with `--index public`.

To see the first-stage hybrid results on their own, use `uv run python -m scripts.indexing --query "natural gas storage"`. Set `RAG_ANSWER_MODEL` to select an OpenAI Responses model with strict function calling. The default answer model is `gpt-6-luna`. Set `RAG_ESCALATION_MODEL` to escalate to a stronger model after a failure: the citation repair and the retry after an investigation use it, the first attempt never does. It is off by default, and a run that escalated saves `escalated` (`citation_repair` or `retry`); every run saves the model of each call in `model_call_log`. Evaluations ignore the setting so their runs stay comparable; the assistant eval's `--escalation-model MODEL` turns it on and records it in the summary. The agent can take up to four retrieval steps before it must answer.

[agent.py](../scripts/rag_assistant/research_agent/agent.py) wires the four nodes together. In [nodes.py](../scripts/rag_assistant/research_agent/utils/nodes.py), `decide` binds the available tools to the [chat model](../scripts/rag_assistant/research_agent/utils/models.py) and calls it with the conversation in `state["messages"]`. The graph routes each tool call to `search`, `read`, or `finish`. A failed citation check gives the model one chance to correct the answer. The [runner](../scripts/rag_assistant/research_agent/runner.py) screens the question and supplies the index and monitoring context for each run.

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

## Run the web page and its API

The `api/` folder is a FastAPI service for the public site and `web/` a React and TypeScript page. A question asked on the page runs the answering step only (`run_question`): no judge review, investigation or retry. The page receives a run ID and follows `/api/runs/{id}/events`, a stream of server-sent events: progress steps while the run works (step names, publishers and months only, never passages, prompts or model text), then, once the run has finished and its citation check has passed, the answer one claim at a time and an end event. Reconnecting replays a working run's steps, or a finished run's answer; `/api/runs/{id}` returns a finished answer as one JSON reply. Once a cited answer has finished, the page offers a copy-link control for `/answers/{id}`, a page anyone can open: it reads the question and answer from the run store through `/api/answers/{id}`, so nothing is run or paid for. Only cited answers are shared: a refusal, a declined question, a citation failure, or an unknown, running or failed ID reads as not found.

A question that ends with a clarifying question (outcome `needs_detail`) streams an `answer` event of kind `clarify` whose message is the fixed question, then `end` with `kind: clarify`; nothing from the run's evidence is sent. The page shows it in place of the answer with a reply box and an "Answer without it" link. `POST /api/runs/{id}/reply` (`{"reply": ...}`) answers the same question again with the reply, and `POST /api/runs/{id}/skip` answers it as asked; both keep the same ID, so the page follows `/api/runs/{id}/events` again. Each question takes one reply or skip (two sent at once run once); a second one, or one for a question that did not ask, gets a fixed refusal. The run checks the reply like a question. A reply does not use one of the visitor's daily questions but is turned away once the day's spend cap is reached, and gets the busy reply when no run slot is free. The run store keeps the clarifying run (`clarify_run`) and the screened reply (`reply`) beside the answering run; the event store keeps one event per question: the clarifying question's event (outcome `clarify`) is replaced by the answer's, flagged `clarified`, with both runs' seconds, tokens and costs. An answer given with a reply carries it as `detail_reply`, which the page and the share link show as "Asked about: …" between the question and the answer; feedback is taken only once the question is answered, and its retry answers with the reply too.

Under a finished answer, refusal or citation failure (not a declined question), a visitor can give a thumbs-down with a typed reason. `POST /api/runs/{id}/feedback` screens the reason with the question checks (`feedback_refusal`: length cap, then the instruction-override screen; personal data is redacted) and returns a feedback ID; `/api/feedback/{id}/events` streams the investigation and any retry, then a `diagnosis` event (the investigator's stage and the outcome: `retried`, `no_retry`, `kept_first` when the retry found no answer, or `retry_failed`), then a retry's answer claim by claim, which has its own share link. This runs the `rag_assistant` graph's own investigate and retry steps with the run store as their run location (`pipeline(..., runs=store)`), so the first run is read from and the retry saved to the store, never `data/`; the retry is not graded by a judge. Each answer takes one feedback that is running or has finished, so a question is retried at most once; after a failed investigation (including one cut off by a restart) it can take a new one. The feedback, its diagnosis and outcome are saved in the store's `feedback` table; the investigator's working copies and diagnoses sit in `investigations/` beside the SQLite file. Feedback makes paid model calls (the investigator, and the retry on the escalation model when one is set).

```sh
uv run python -m api            # http://127.0.0.1:8000, health check at /api/health
cd web && npm install && npm run dev   # the page, with /api proxied to the API
```

Settings come from the environment: `RAG_API_INDEX` chooses the index (`full` by default, `public` on the server, which leaves out the Bank of England), `RAG_API_RUN_STORE` the SQLite file that keeps visitors' runs (default `api/runs/runs.sqlite3`, ignored by git and apart from the runs under `data/`), `RAG_API_MAX_RUNS` how many questions are answered at once (default 2), `RAG_API_EVENT_STORE` the SQLite file of question events for the dashboard (default `events.sqlite3` beside the run store), `RAG_API_VISITOR_KEY` the secret that keys anonymised visitor IDs (set it in the server's secrets; the API refuses to start on the public index without it, and on the full index each process makes its own, so IDs last only until a restart), `RAG_API_DASHBOARD_PASSWORD` the password of the monitoring dashboard (set it in the server's secrets; unset, the dashboard refuses every request), `RAG_API_SPEND_CAP_USD` the global daily spend cap in dollars (default 2), `RAG_API_SPEND_KEY` an admin key for reading the model gateway's spend when `RAG_GATEWAY_KEY` is not one, and `RAG_API_EXAMPLE_ANSWER` the share ID of a cited answer the first page shows as its worked example (unset, the page shows only the question box and "how it works"). Each question leaves one event (`api/events.py`): the anonymised visitor ID (an HMAC of the address, which is never stored), the redacted question, the outcome (cited answer, evidence gap, refusal with its kind, citation failure, out of scope, capped, error), and the saved run's seconds per step, tokens, models, escalation and estimated cost; a failure to write it is logged and never fails the question. The dashboard at `/dashboard` (linked from nowhere) asks for that password and shows questions, visitors and returning visitors (seen on an earlier day) per UTC day, and each day's outcomes, and lists every piece of feedback newest first with its question, reason, the investigator's diagnosis stage and what the retry did (no retry, retried, kept the first answer, retry failed, or the investigation failed). Each finished or failed investigation leaves one row in the event store's `feedback` table. Export feedback saves a JSON file of each piece with the saved run it is about and the retry's saved run, for turning into graded examples (`load_feedback_export` in `api/dashboard.py` reads it back as `SavedRun`s). The page reads `/api/dashboard` and `/api/dashboard/feedback/export`, which take the password in the `X-Dashboard-Password` header and open the event store read-only (the export also reads the saved runs from the run store; a run no longer there is exported as `null`). Records are kept for 90 days, then reduced to counts (`api/retention.py`): the API runs the job on start and once a day, and `uv run python -m api.retention` runs it by hand and prints how many rows lost text and how many days were rolled up. Past the cutoff it removes the question text of question events, the question and reason of feedback events, the reason and investigator's record of feedback in the run store, and the investigator's folders beside the run store; runs no share link can open (refusals, failed runs) are deleted. Each whole UTC day before the cutoff is then kept only as the dashboard's figures for that day (table `day_totals`, with the day's feedback count) and its question and feedback rows are deleted, anonymous visitor IDs included, so the dashboard's figures for old days are unchanged but a visitor back after 90 days counts as new (Karim, 2026-12-14). A cited answer's saved run is kept so its share link still opens. Running it again changes nothing. One process holds the index's Chroma collection and answers on threads; beyond the cap a question gets a "busy, try again shortly" reply. Each stored run is the saved-run record (`SavedRun`), so the investigator can read it. Asking a question makes paid model calls. Check the page with `npm run typecheck` and `npm test` in `web/`.

The page `/answers` lists shared answers for browsing, newest first, from `/api/answers`. For now an answer is listed only when you mark it; marking keeps the list in the run store beside the runs and never edits a saved run. The command takes the ID in the share link or the saved run's own run ID, and refuses an unknown ID or a run that is not a cited answer:

```sh
uv run python -m api.shared add RUN_ID      # list it
uv run python -m api.shared remove RUN_ID   # take it off the list
```

Two replies have a fixed shape for the checks that will produce them: a question the scope check finds out of scope ends as a finished run of kind `out_of_scope` with a fixed friendly message, and a visitor over a daily limit, or anyone once the global spend cap is reached, gets a 429 reply `{"status": "capped", "message": ...}` (`capped_reply` in `api/app.py`), which the page shows with a link to the shared answers, still open to them.

Each visitor (by anonymised ID) can ask 20 questions per UTC day, the day the dashboard uses (`api/limits.py`). A piece of feedback counts as a question, since it runs the investigator and maybe a retry. The question is counted when it is accepted, after the length cap (an over-long question is refused at no cost and not counted) and before the screens, so a question or reason the screens decline has used one; a busy reply or feedback already given hands it back. The count lives in the event store's file, in its own table `visitor_days` holding only the visitor ID, the day and the number asked, so it survives a restart, and earlier days' rows are dropped. The 21st gets the capped reply and an event with outcome `capped` and kind `visitor_limit`. If the count cannot be read or written, the question goes through and the error's type is logged.

The whole site also stops at a global spend cap, $2 per UTC day by default (`RAG_API_SPEND_CAP_USD`, `api/spend.py`). It is checked right after the visitor limit, for questions and feedback alike. Once the day's spend has reached the cap, each new question or feedback gets the capped reply with its own message and an event with outcome `capped` and kind `spend_cap`, and the visitor's question is handed back. Runs already going finish, shared answers stay open, and the cap lifts at the next UTC day. With the model gateway (`RAG_GATEWAY_URL`) the day's spend is the gateway's own spend log (`/spend/logs`, read with `RAG_API_SPEND_KEY`, else `RAG_GATEWAY_KEY`), which also counts feedback's investigations and retries. Without it (local runs), it is the sum of the day's question events' costs, which leaves those out. A spend that cannot be read caps the question and logs the error's type: the visitor limit lets questions through on an error because this cap bounds the day.

## Investigate a user's answer

Submit a question to `rag_assistant` in LangGraph Studio or to the CLI. Each completed live answer includes a run ID, the metric scores and judge reasons, and any automatic diagnosis. Set `RAG_INVESTIGATE_THRESHOLDS` in the project `.env` to a JSON object mapping the metrics you care about to their minimum acceptable scores. The default is `{"faithfulness":0.7,"correctness":0.7}`. The other supported keys are `context_relevancy` and `answer_relevancy`. A score strictly below its threshold triggers one investigation covering all failed metrics for that answer. Two signals from the agent itself also trigger an investigation, even when every metric passes: no verified answer ("I couldn't verify an answer", or citations that failed), and a partial answer whose `Evidence gap:` line says what it could not support. Without a reference, faithfulness is the only judged check, and an answer that says nothing, or says only what it found, contradicts nothing. The investigator decides from the saved searches whether the evidence was within reach (retrieval, with a retry hint) or not published, in which case the refusal stands. If the retry returns no answer while the first attempt had cited findings, the user keeps the first answer. An empty object disables automatic triggers. Live grading and triggered investigations use paid model calls.

**Retry.** When a diagnosis is `retrieval` or `answer_citation`, the investigator also writes a one-sentence `retry_hint` saying where to look, such as the publisher, release or evidence to re-read. The graph then asks the research agent the same question once more with that hint, and reviews the new answer. The result shows the retry's `answer` and `review`, and keeps the original answer, its cited answer (`cited`), its review and the diagnosis in `first_attempt`. There is at most one retry per question: if the retry fails again, the graph stops. Other diagnoses (`evaluation`, `reranking`, `healthy`, `insufficient_evidence`) never retry. The hint is screened like a question, and it is withheld if it repeats a figure from your reference answer, so the grade stays meaningful. The retry is saved as its own run with `retry_of` and `retry_hint`, and the judge grades it against your original question. The standalone answer and agent evaluations score the initial research run. The paired assistant evaluation includes the review and retry. A retry costs another research run and another round of judging.

Faithfulness can be evaluated against the retrieved evidence. To evaluate correctness, give Studio an optional `reference_answer` or use `--reference-answer` in the CLI. The reference goes to the correctness judge after the research agent answers. Without a reference, the review marks correctness unavailable. Benchmark runs already supply reference answers and use their saved scores for automatic investigations.

Users can flag a passing or ungraded answer. In the `rag_assistant` thread that produced it, submit only a `reason`. For an answer from another thread or a benchmark, add its `run_id`, or select `investigate_answer`, which runs the investigation step on its own. Give the `run_id` plus a `reason`, such as “I asked for the change since October, but the answer compares against November.” The same feedback works from the terminal:

```sh
uv run python -m scripts.rag_assistant.investigator_agent RUN_ID --reason "The answer compares the wrong months."
```

A reason passes the same checks as a question, in the same order, before it reaches the investigator: over 1,000 characters it is declined as `over_length`, and an instruction override is declined as `security_decline`, with no investigation or retry (the result's `declined` holds the outcome and the message; the CLI exits with status 1). Personal data in a reason is redacted before the investigator sees it.

Each live query has its own directory under `data/answer-eval/live/RUN_ID/` (override the parent with `RAG_LIVE_RUN_DIR`). It contains the saved answer, scores, and any diagnoses in `investigations/`. The report records the trigger, observed evidence, possible causes and missing evidence. Repeated identical triggers reuse the saved diagnosis. To investigate a benchmark answer manually, add `--run-dir data/answer-eval/runs/EXPERIMENT`. For older exports from a custom archive, add `--archive PATH`. New runs record the agent's tool calls in order, candidate and selected refs, and the evidence refs shown to each model call. They also record each answer-model call's model, seconds and input, output and cached tokens (`model_call_log`), and each search's seconds in all and for its keyword, vector and rerank parts (`seconds` in its search entry). New runs also record `as_of`, the date the agent was told was today (the day of the run unless an evaluation pinned it with `--as-of`); a retry after an investigation uses its first attempt's date, and the investigator sees it in the run trace. Older runs can still be investigated using the evidence they saved.

## CI and releases

GitHub Actions lints the code with ruff, runs the offline test suite, validates the evaluation scorecard, builds and smoke-tests the Linux container and the production image on pull requests, pushes to `main`, and version tags, all on Ubuntu runners. A newer push to a pull request cancels its older run. To check a branch that has no pull request yet, start the workflow from the Actions tab with "Run workflow". Run the same lint check locally with `uv run ruff check .`. The rules are ruff's defaults with the exceptions listed, each with its reason, under `[tool.ruff.lint]` in `pyproject.toml`.

To publish the first release, merge the tested changes into `main`, then tag that commit:

```sh
git switch main
git pull --ff-only
git tag -a v0.1.0 -m "Release v0.1.0"
git push origin v0.1.0
```

Pushing a `vMAJOR.MINOR.PATCH` tag runs CI on the tagged commit. Once the checks pass, the workflow creates a GitHub Release with generated notes, source archives and the evaluation scorecard from that commit. If uploading the scorecard fails, rerunning the failed job resumes the draft. [Workflow](../.github/workflows/tests.yml)

## Public index bundles

The deployed site answers from the public index, shipped as a versioned bundle: the passage corpus, the current keyword index generation and one Chroma collection, with a manifest of the passage count, digests of the passage IDs and of their text, the publishers and the bundle file's size and digest. Packing checks that the corpus, keyword index and Chroma collection hold the same passages with the same text, refuses any publisher the source registry (`sources.json`) does not allow publicly (a `licence`, a `credit` and `"public_index": true`), and it unpacks and checks the bundle before putting it in the store. Where the app runs, a bundle is served only after it matches its manifest, which records the passage IDs and a digest of each passage's text; the previous one is kept for rollback. A switch deletes nothing. The store is a folder for now. No paid API is called, but Chroma reads `OPENAI_API_KEY` to rebuild the collection's embedding function.

```sh
# On the Mac
uv run python -m scripts.deploy pack --archive data/public.sqlite3 --collection COLLECTION --store STORE
# Where the app runs
uv run python -m scripts.deploy install VERSION --store STORE --root INDEX_ROOT
uv run python -m scripts.deploy rollback --root INDEX_ROOT   # or: switch VERSION, status
```

The served index is `INDEX_ROOT/current` (`scripts.deploy.bundle.served`). A process keeps the bundle it opened until it restarts, so once the app has restarted on the current bundle, `prune --root INDEX_ROOT` deletes every bundle other than the current and previous ones.

## Production image

`deploy/compose.yaml` runs the public site as it runs on the server: the API (`deploy/api.Dockerfile`, without Torch, which only PDF table extraction needs) and a Caddy proxy (`deploy/proxy.Dockerfile`) that serves the built page and passes `/api/` to the API. Only the proxy publishes ports (80 and 443, or `RAG_HTTP_PORT` and `RAG_HTTPS_PORT`). `SITE_ADDRESS` is `:80` (plain HTTP, for the private tunnel) until there is a domain; set it to the domain and Caddy gets a certificate and redirects HTTP to HTTPS, or to `localhost` for a local certificate.

The data volume (`RAG_DATA`: a named volume by default, the data disk's mount point on the server, owned by UID 1000) holds `index/` (bundles, installed with `python -m scripts.deploy install ... --root /srv/rag/index`), `archive/eia.sqlite3` (the full archive, which lookups by reference read and which is never served whole) and `runs/` (visitors' runs). The API serves the bundle that was current when it started (`RAG_API_BUNDLE_ROOT`), so restart it after a switch. Its health check, `/api/health`, answers 200 only once the index's collection has opened and its vectors are loaded, with the archive and keyword index in place; until then it answers 503. The API trusts `X-Forwarded-For` only from the proxy's fixed address (172.30.115.10 on the compose network), and Caddy sets that header to the visitor's address, so the visitor ID is derived from the real client. Keys, including the required `RAG_API_VISITOR_KEY`, are passed through from the environment of whoever starts Compose; nothing secret is in the images or the compose file. The volume is mounted writable: a search takes a lock file beside the keyword index.

```sh
export COMPOSE_FILE=deploy/compose.yaml OPENAI_API_KEY=not-a-key   # a real key to answer questions
export RAG_API_VISITOR_KEY=$(openssl rand -hex 32)   # required; keep the server's in the parameter store
docker compose build
docker compose run --rm --no-deps api python -m scripts.deploy.fixture /srv/rag   # a tiny index, for a check
docker compose up --wait
curl http://127.0.0.1/api/health
```

**Memory and machine size** (measured 2026-12-14 with the API image and the real public index, 217,504 passages, no paid calls): the API process holds 1.65 GiB once its collection is loaded (peak 1.74 GB while loading, about 6 minutes from a bind mount on the Mac), and its first keyword searches add about 0.1 GiB. Runs in flight were not measured, as they make paid calls. With the proxy, Docker and the operating system that leaves too little headroom on 2 GiB, so the recommended size is the cheapest 4 GiB machine (2 vCPUs, for example t4g.medium if the image is built for ARM, otherwise t3.medium); confirm with a few runs in flight before choosing.

**Model gateway.** With the `gateway` profile and `RAG_GATEWAY_URL=http://gateway:4000`, every model call goes through a self-hosted LiteLLM gateway that holds the provider keys and costs each call; without them the API calls OpenAI and Cohere itself. See [gateway.md](gateway.md).

CI runs these steps on every push (the `production-image` job), and a tagged release waits for them.

## The daily run

On the server, one command updates the public index each day:

```sh
uv run python -m scripts.daily --bundle-root INDEX_ROOT
```

In order it backs up the archive to `data/backups/` (the last seven daily copies are kept), collects EIA news, ONS, BLS, the Federal Reserve, the Bank of England Database and the House of Commons Library from each one's resume checkpoint through today (through the licence gate, as `--server` does; a source with no checkpoint yet starts at the registry's `coverage_start`, 2025-01-01, which for the two newest sources is one download per series and a few feed pages), summarizes new EIA news documents, exports the corpus, builds a keyword generation, embeds new or changed passages, builds the public index, checks it, and stages it as a bundle under `INDEX_ROOT` that is served only once it matches its manifest. It stops at the first failed step, and nothing before the switch changes what is served. The checks (`scripts/daily/checks.py`) block the switch if the new public index holds fewer passages than the served one, lacks a served passage ID or holds different text under it, finds nothing for one of the fixed keyword-only sanity searches (`scripts/daily/sanity_searches.json`, one per public publisher; a publisher in neither index yet is listed as not collected), or holds a publisher the source registry keeps out; the record names the check that failed. Each run is recorded in `data/daily-runs/VERSION.json`: start, end, each step's outcome, what was added and, after a successful run, each publisher's latest release and collection date. The embeddings and summaries are paid calls; run it locally only on a copy of the archive. They are held under ingestion's own daily spend cap, separate from the visitors' cap: set `INGESTION_DAILY_CAP_USD` (in dollars; $0.20 for the server), which has no default. Each call is priced from its token counts and the per-model prices in `scripts/daily/spend.py` before it is sent; one that would take the day's spend (this run's plus earlier runs recorded for the same day) past the cap is not sent, the run stops with status `capped` (exit status 3) and the previous index stays served. Each record keeps the cap and what the run spent per model. Once the self-hosted gateway exists, these calls should go through it with their own budget instead. After each run the command records it for the dashboard, in its own table `ingestion_runs` of the event store (`RAG_API_EVENT_STORE`, by default `events.sqlite3` beside the API's run store `RAG_API_RUN_STORE`; never the archive): status, the step that stopped it and why, documents added, passages embedded, spend and coverage. A run that did not succeed (failed, capped, busy because another run held the archive, interrupted because it crashed or was killed outside a step, or any later status such as blocked; read from the run's record, not its exit status) sends one alert naming the step, the reason and the run time (`scripts/daily/report.py`). The email channel is spec 3's and does not exist yet, so for now the alert is written to standard error, where the scheduler's log keeps it.

STEO and Ofgem need PDF table extraction, which is too slow for the server, so they are refreshed from the Mac (about once every two weeks):

```sh
uv run python -m scripts.mac_refresh --server-archive SERVER_ARCHIVE
```

It checks the server's archive out (a `<archive>.checkout.json` file beside it), copies it to the Mac's `data/eia.sqlite3` (the Mac's previous archive is backed up to `data/backups/` first), runs the `eia_steo` and `ofgem` collectors from their checkpoints with table extraction, and checks the result in: the server backs up its archive (`-before-checkin`, the last four kept) and replaces it, then the check-out is removed. A check-in is refused if the server's archive changed since the check-out (diverged archives are never merged) or the upload fails SQLite's integrity check. A failed collection or a refused check-in uploads nothing and releases the archive; what was collected stays only in the Mac's copy, and the next check-out overwrites it (the Mac keeps its last two backups). While the archive is checked out the daily run waits, looking again every ten minutes, and records the wait (`waited_for_checkout`); a check-out older than a day stops it with status `blocked` (exit 4) and is left in place. Once you know the refresh is no longer running, drop it with `--release`, which uploads nothing. The server is reached as a path for now (a mounted disk); a remote transport goes beside `LocalServer` in `scripts/daily/checkout.py` once the server exists.

## Security and tracing

A question over 1,000 characters (`MAX_QUESTION_CHARS` in `scripts/rag_assistant/research_agent/utils/question_checks.py`, which also fixes the order of the checks) is refused with its own outcome, `over_length`, before anything is screened, searched or sent to a model. A question that passes the screens gets a scope check: one call to the default model, started with the run so it overlaps the first search, that answers `in_scope` or `out_of_scope`. Out of scope ends the run after its first search with a short out-of-scope message and the outcome `out_of_scope`; a check that fails or is not back within 10 seconds of that search lets the run go on (the answer is still only quoted claims). A question whose answer would differ by country or region and that names none (a bill, price or rate the archive reports for several countries) gets `needs_detail` with the detail `place`: the run ends after its first search with a fixed clarifying question (`CLARIFYING_QUESTIONS`), outcome `needs_detail`, and saves `detail_kind`. `run_question(question, detail=reply)` answers the original question with the visitor's reply added to the prompt and never asks again; the reply passes the same checks as a question and is redacted, and the run saves it as `detail_reply`. `clarify=False` answers the question as asked (the visitor skipped the clarifying question). Whether the check asks at the right times is measured on a labelled set of 20 visitor-style questions (`evals/guardrails/clarify_questions.json`: 8 that must ask for a place, 8 whose place is named or fixed by a publisher or measure, 4 edge cases), run with `uv run python -m evals.guardrails.clarify` (paid, one scope-check call per question), which prints each verdict and lists the missed asks and the wrong asks apart. The gate counts `needs_detail` as its own outcome and continues a question once with its `reply` from the question file; the assistant eval scores a clarifying question 0 without a judge call and counts them. The run saves `scope_check` (verdict, tokens, seconds), and its call counts in the run's model calls and token totals. A retry after an investigation skips it. So does a skipped clarifying question, since the question already passed one; a reply is checked again together with the question. `RAG_SCOPE_CHECK=off` turns it off; the offline tests do, and so do the evals and benchmarks other than the quality gate (`--scope-check` turns it on for the assistant eval), so they make no extra paid call per question. The agent screens questions and retrieved text for common instruction overrides and masks common email, formatted phone, SSN, payment-card, and IPv4 patterns. It checks quotes against both the evidence shown to the model and the original source, ignoring spacing, typography and a full stop, semicolon, colon or exclamation mark at the quote's end. These rules are heuristic. Names, free-form addresses, and unfamiliar formats may remain. The evaluation judge routes flagged question–passage pairs to local human review. The agent sends screened question and passage text to Cohere and retains original references for citation checks.

Each agent question emits one JSON summary on stderr, including early exits and provider errors. It covers the research agent only: grading and investigation are not counted in its time or model calls, and feedback on an earlier answer emits none. When LangSmith tracing is configured, the summary is exported even though the graph keeps prompts and evidence out of traces, because it holds only counts. The `run_id` matches the returned answer and the optional LangSmith summary. Fields cover outcome, elapsed time, model-call time, completed BM25 and vector search timings, retrieval attempts, citation repairs, and provider-reported answer-model input and output tokens. Compare `calls_with_usage` with `model_calls` to identify incomplete token totals. Summaries contain no questions, answers, passage text, tool arguments, or exception messages. To keep a CLI run’s summaries and other stderr diagnostics, append `2>>data/agent-runs.log` to the command. The implementation draws on the course’s [structured monitoring example](https://github.com/pdichone/production-course-main-code/blob/main/monitoring.py).

The retrieval evaluation notebook saves per-configuration scorecards alongside its rankings. Each method has its own latency, embedding input tokens, and Cohere billed search units. These measurements cover successful collection stages and are reused with the rankings. Failed attempts can incur additional charges. Missing measurements on older runs stay empty. Judge usage is recorded separately for saved grades.

The security module adapts Paulo Dichone’s course code with permission. [Original security patterns](https://github.com/pdichone/production-course-main-code/blob/main/security_patterns.py)
