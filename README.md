# AI Code Reviewer

A GitHub App that reviews pull requests with an LLM. When a PR is opened or updated, it reads the diff, pulls in related code from the rest of the repository, asks the model for problems, checks the answer, and posts comments on the exact lines, with one-click suggested fixes.

Works with Anthropic, OpenAI, Gemini, GitHub Models, or a local model through Ollama (free, no key).

## How it works

```
GitHub ──webhook──▶ API (FastAPI)
                     verify HMAC signature, drop duplicate deliveries,
                     rate-limit per installation, reply 202 in milliseconds
                         │
                         ▼
                    Redis queue (RQ) ── one job per commit, retried with backoff
                         │
                         ▼
                    Worker
                     1. installation token (app JWT → token, cached)
                     2. fetch PR files, skip lock files / generated / binary / huge diffs
                     3. repo context: index the default branch into function-level chunks,
                        find definitions of functions the change calls (+ optional embeddings)
                     4. prompt the LLM with numbered diff + related code, require JSON
                     5. validate every comment (file exists, line is in the diff, severity, dedupe, cap)
                     6. post one review with line comments and ```suggestion blocks
                     7. record time, tokens, cost and comments in Postgres
                         │
                         ▼
                    Dashboard (/dashboard) and JSON stats (/api/stats)
```

## Features

- **Webhook security:** HMAC-SHA256 verification with constant-time comparison; fails closed if no secret is configured
- **Exactly-once reviews:** delivery IDs are deduplicated in Redis, jobs are keyed by `repo#pr@sha`, and the database refuses to review the same commit twice. Failed or stuck reviews can be retried
- **Background processing:** RQ worker with 3 retries (15s, 60s, 180s), so GitHub's 10-second webhook limit is never a problem
- **Repo context:** the default branch is downloaded once per commit, split into functions and classes (Python via `ast`, other languages via patterns), and searched by the names the change calls. With an embedding provider set, pgvector similarity search is added on top
- **Checked model output:** comments on lines outside the diff, unknown files, bad severities and duplicates are removed before posting; the review says how many were removed and why
- **Large PRs:** files are batched across several LLM calls; lock files, generated code, assets and oversized diffs are skipped and listed
- **Cost tracking:** tokens and cost per review, from prices you set
- **Rate limiting:** reviews per installation per hour
- **Evaluation harness:** 21 planted-bug and clean cases, scored for recall and precision, with and without repo context
- **Dashboard:** reviews, comments by severity, average time, tokens and cost

## Stack

Python, FastAPI, Redis + RQ, PostgreSQL + pgvector, httpx, Docker Compose, pytest, GitHub Actions.

## Running locally

You need Docker Desktop, Python 3.12+ and Node.js (for the webhook tunnel).

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
pytest
```

Fill in `.env` (see below), then start the API, worker, Redis and Postgres:

```powershell
docker compose up --build
```

Forward GitHub's webhooks to your machine:

```powershell
npx smee-client --url https://smee.io/YOUR_CHANNEL --target http://localhost:8000/webhook
```

- Health check: http://localhost:8000/health
- Dashboard: http://localhost:8000/dashboard

After changing `.env`, run `docker compose down` and then `docker compose up`. Containers only read `.env` when they're created.

## Configuration

| Variable | Meaning |
|---|---|
| `GITHUB_APP_ID` | the App ID from the GitHub App settings |
| `GITHUB_PRIVATE_KEY_PATH` | path to the app's `.pem` key (default `github-app.pem`) |
| `GITHUB_PRIVATE_KEY` | the key itself, for hosts where a file is awkward (`\n` for newlines) |
| `GITHUB_WEBHOOK_SECRET` | same value as the app's webhook secret |
| `LLM_PROVIDER` | `anthropic`, `openai`, `gemini`, `github` (GitHub Models, token with `models:read`) or `ollama` (local, no key; set `LLM_MODEL` to a model from `ollama list`; inside Docker set `LLM_BASE_URL=http://host.docker.internal:11434/v1`) |
| `LLM_API_KEY` | API key for that provider |
| `LLM_MODEL` | model id. Defaults: `claude-sonnet-5-5` (Anthropic), `gemini-3.8-flash` (Gemini), `openai/gpt-4.1-mini` (GitHub Models). Required for OpenAI |
| `LLM_BASE_URL` | optional; for proxies or OpenAI-compatible servers |
| `LLM_TIMEOUT_SECONDS` | how long to wait for one model reply (default 180; raise it for slow local models) |
| `LLM_INPUT_COST_PER_MTOK`, `LLM_OUTPUT_COST_PER_MTOK` | USD per million tokens, from your provider's pricing page; used for cost tracking |
| `EMBEDDING_PROVIDER` | optional: `openai` or `gemini`, adds vector search to repo context |
| `EMBEDDING_API_KEY`, `EMBEDDING_MODEL` | defaults to the LLM key if the provider is the same; OpenAI defaults to `text-embedding-3-small` |
| `MAX_COMMENTS` | comments per review (default 10) |
| `REVIEWS_PER_HOUR` | per installation, `0` for no limit (default 30) |
| `DASHBOARD_TOKEN` | if set, the dashboard needs `?token=...` |

## GitHub App setup

1. Settings → Developer settings → GitHub Apps → New GitHub App
2. Webhook URL: your smee URL (local) or `https://your-host/webhook` (deployed); webhook secret: same as `.env`
3. Repository permissions: **Pull requests: Read and write**, **Contents: Read-only**
4. Subscribe to events: **Pull request**
5. Copy the App ID into `.env`, then under Credentials → Key pairs create a key and save it as `github-app.pem`
6. Install the app on a repository and open a pull request

## Evaluation

`eval/` contains 21 small pull requests:

- 16 have one planted bug: off-by-one errors, division by zero, SQL injection, path traversal, XSS, a hardcoded secret, a missing `await`, `None` dereference, mutable default arguments, mutating a list while iterating, wrong units and more. 3 of them can only be spotted by looking at related code elsewhere in the repo.
- 5 are clean changes, used to measure false alarms.

```powershell
python -m eval.run_eval --compare
```

This runs every case with and without repo context, using the model in `.env`, and prints:

- **recall:** planted bugs caught, within 2 lines of the bug
- **precision:** comments that were real problems
- **false alarms** on clean changes
- **context-only bugs caught**

You can also run it on GitHub: Actions → evaluation → Run workflow. The default provider is GitHub Models, which is free and needs no key. The tables appear on the run's summary page.

Full results are saved to `eval/results/`. Cases that fail because of provider overload, timeouts or network problems are retried, and if they still fail they're listed separately and left out of the scores. Run `python -m eval.run_eval --compare --resume` to redo only those cases.

## Deploying

The app needs a public HTTPS URL for the webhook, plus four processes: the API, the worker, Redis and Postgres with pgvector. Any host that runs Docker works:

1. Copy the project to the server, create `.env`, and set `GITHUB_PRIVATE_KEY` (or upload the `.pem`)
2. `docker compose up -d --build`
3. Put HTTPS in front of port 8000 (a reverse proxy like Caddy, or the platform's built-in HTTPS)
4. In the GitHub App settings, change the webhook URL to `https://your-host/webhook`
5. Set `DASHBOARD_TOKEN` so the dashboard isn't public

On platforms that run services separately, create a web service (`uvicorn app.main:app --host 0.0.0.0 --port 8000`), a worker service (`rq worker --url $REDIS_URL --with-scheduler reviews`), a Redis instance and a Postgres instance with the `vector` extension, and give both services the same environment variables.

## Project layout

```
app/
  main.py              webhook endpoint
  webhooks.py          which events need a review
  dedupe.py            delivery ID dedupe
  ratelimit.py         per-installation limit
  jobs.py              queueing (RQ)
  worker.py            job entry point
  dashboard.py         /dashboard and /api/stats
  github/              signature check, app auth, REST client
  llm/                 Anthropic, OpenAI, Gemini, embeddings
  review/              diff parsing, filters, prompt, validation, rendering, service
  context/             chunking, indexing, symbol + vector retrieval
  store/               Postgres (and in-memory for tests), schema.sql
eval/                  cases, scoring, runner
tests/                 pytest suite (Postgres tests run when TEST_DATABASE_URL is set)
```
