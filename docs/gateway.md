# The model gateway

On the server, every paid model call can go through a self-hosted [LiteLLM](https://github.com/BerriAI/litellm) gateway: the research and investigator agents' chat calls, the scope check, query embeddings and Cohere reranks. The gateway holds the provider keys, costs each call and (dashboard 07) will hold the daily budget. Without it, nothing changes: the app calls OpenAI and Cohere directly, as local runs, evals and the CLI always do.

## How it works

- `scripts/gateway.py` reads `RAG_GATEWAY_URL`. Unset or empty, chat and embedding calls go to `https://api.openai.com/v1` with `OPENAI_API_KEY` and reranks to Cohere with `COHERE_API_KEY`. Set (for example `http://gateway:4000`), they go to `RAG_GATEWAY_URL/v1` and `RAG_GATEWAY_URL/v2/rerank` with `RAG_GATEWAY_KEY`.
- The privacy screening runs before any request is built, so the gateway receives the same screened text the provider would.
- The gateway reports each call's cost in the `x-litellm-response-cost` response header. Chat calls read it from LangChain's response headers (`include_response_headers`); reranks read it from Cohere's raw response; embeddings read it in a response hook on the embedder's HTTP client (the request itself is Chroma's, so vectors and the index are unchanged).
- The saved run keeps each model call's `cost_usd` in `model_call_log` and each rerank and query embedding in `service_call_log` (kind, model, `cost_usd`, `cost_source`: `gateway`, `estimate` or none). A call the gateway did not cost is estimated in the app: model calls from their tokens and `run_figures.PRICES`, embeddings from the provider's reported token count. A rerank without the gateway has no cost (Cohere reports search units, not dollars) and is counted as unpriced.
- Each question's event (`api/events.py`) stores `cost_usd` (the sum of its calls' costs), `cost_by_model` and `unpriced_calls`. The dashboard's money section shows today's spend (UTC), the cost per question that ran, and spend by model, per day and for today.
- The API's global spend cap (`api/spend.py`) reads the day's spend from the gateway's `/global/spend/provider?start_date=DAY&end_date=DAY` (UTC days, both included; sums the spend log by provider; not an Enterprise route in `litellm/proxy/spend_tracking/spend_management_endpoints.py`, read 2026-12-14 on `main`, not yet checked against v1.113.4). It needs the master key or an admin key: a virtual key without admin rights (dashboard 07) would make every read fail and so cap every question.
- Not in the event: the investigator and retry that a visitor's feedback starts (they go through the gateway, so the gateway's own spend includes them), and ingestion's embeddings and summaries (which have their own cap, `scripts/daily/spend.py`; the daily run's embeddings go through the gateway when its environment sets `RAG_GATEWAY_URL`, its summaries do not yet).

## Switching it on

On the server, with the same secrets store as the other keys:

```sh
export COMPOSE_FILE=deploy/compose.yaml COMPOSE_PROFILES=gateway
export LITELLM_MASTER_KEY=sk-$(openssl rand -hex 32) LITELLM_SALT_KEY=$(openssl rand -hex 32) LITELLM_DB_PASSWORD=$(openssl rand -hex 24)
export RAG_GATEWAY_URL=http://gateway:4000 RAG_GATEWAY_KEY=$LITELLM_MASTER_KEY
export OPENAI_API_KEY=... COHERE_API_KEY=...   # read by the gateway
docker compose up -d
```

Keep `LITELLM_SALT_KEY` fixed once set. The API uses the master key for now; dashboard 07 can give it a virtual key with its own budget instead. `RAG_GATEWAY_URL` unset turns it off again (the API then needs the provider keys itself). The checks after deploy (a call is costed, no prompt text in the logs or database) are dashboard 10, a manual list with real keys.

## LiteLLM findings (checked 2026-12-14, version v1.113.4)

- **Version.** Latest release v1.113.4 (2026-12-13), pinned in `deploy/compose.yaml` as `ghcr.io/berriai/litellm:v1.113.4` with its digest. LiteLLM's Docker quick start advises pinning a tested release tag or digest; from v1.111.0 the image runs as a non-root user. https://github.com/BerriAI/litellm/releases/tag/v1.113.4, https://docs.litellm.ai/docs/proxy/docker_quick_start
- **Cost tracking.** Every response carries `x-litellm-response-cost` (dollars), with breakdown headers (`-input`, `-output`, `-cache-read`); spend is also written per call to the `LiteLLM_SpendLogs` table, which needs a database. Spend reports by tag and non-admin `/spend` access are Enterprise. https://docs.litellm.ai/docs/proxy/cost_tracking; header names from `litellm/proxy/common_request_processing.py` at v1.113.4.
- **Budgets.** A whole-proxy budget is `max_budget` plus `budget_duration` under `litellm_settings`; it needs a database (without one the proxy warns and serves past the budget), and `budget_duration` is required when a database is connected. Key, team and model budgets are in the open-source tier. The error returned once over budget is not documented on that page: dashboard 07 must test the refusal it maps to the capped message. https://docs.litellm.ai/docs/proxy/proxy_budget, https://docs.litellm.ai/docs/proxy/config_settings
- **Fallbacks.** `router_settings.fallbacks: [{"model": ["fallback"]}]`, plus `context_window_fallbacks` and `num_retries`; not marked Enterprise. None configured (one provider, decided 2026-12-14). https://docs.litellm.ai/docs/proxy/reliability
- **Cohere rerank.** Supported (Cohere v1 and v2 clients), with cost tracking for all supported models. The proxy serves `/rerank`, `/v1/rerank` and `/v2/rerank` (`litellm/proxy/rerank_endpoints/endpoints.py`), so the Cohere SDK works against it unchanged. Its price list has `rerank-v5.0-pro` at $0.05 per million input tokens (`model_prices_and_context_window.json` at v1.113.4). So rerank goes through the gateway and is costed by it. https://docs.litellm.ai/docs/rerank
- **Message contents.** `litellm_settings.turn_off_message_logging: true` keeps messages and responses out of every logging callback while spend is still tracked; a per-request header can undo it only for keys whose metadata sets `allow_client_message_redaction_opt_out`. `general_settings.store_prompts_in_spend_logs` (off by default; set false explicitly) is what would put prompts and responses into the database. LLM exceptions are written to the database unless `disable_error_logs: true` (set, since an error can quote the request). Production advice: `LITELLM_LOG=ERROR` to silence per-request info logs. https://docs.litellm.ai/docs/proxy/logging, https://docs.litellm.ai/docs/proxy/config_settings, https://docs.litellm.ai/docs/proxy/prod
- **Licence.** MIT, except anything under `litellm/enterprise/`, which has its own licence (https://github.com/BerriAI/litellm/blob/v1.113.4/LICENSE). Enterprise (a paid licence key) covers SSO beyond five users, audit logs, some logging integrations (GCS, Azure Blob, dynamic callback disabling), spend reports and tag-based tracking. Nothing this project uses (proxy, cost header, spend log, global budget, fallbacks, message-logging switch) is marked Enterprise. https://docs.litellm.ai/docs/enterprise, https://www.litellm.ai/pricing
- **Not confirmed from the docs, to check on the server (dashboard 10):** that the cost header is set on embedding and rerank responses as on chat ones; that the Responses API calls the agent makes (`store=False`, encrypted reasoning) pass through unchanged; and what the logs hold at `LITELLM_LOG=ERROR`.
