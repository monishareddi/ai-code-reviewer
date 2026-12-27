# AI Code Reviewer

A GitHub App that reviews pull requests with an LLM and leaves comments on the changed lines.

Right now it receives GitHub webhooks, verifies the signature, drops duplicate deliveries and figures out which PRs need a review. The actual review is next.

## Stack

FastAPI, Redis, PostgreSQL + pgvector, Docker Compose, pytest.

## Layout

```
app/
  main.py            /health and /webhook
  config.py          settings from .env
  webhooks.py        event and action filtering
  dedupe.py          delivery ID dedupe in Redis
  github/
    signature.py     HMAC-SHA256 webhook verification
    auth.py          app JWT + installation tokens
tests/
```

## Running locally

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
pytest
docker compose up --build
```

Set `GITHUB_WEBHOOK_SECRET` in `.env` first. `python -c "import secrets; print(secrets.token_hex(32))"` gives you a good one.

Health check: http://localhost:8000/health

## Hooking it up to GitHub

1. Create a channel on https://smee.io and forward it to the API:
   ```powershell
   npx smee-client --url https://smee.io/YOUR_CHANNEL --target http://localhost:8000/webhook
   ```
2. Create a GitHub App (Settings → Developer settings → GitHub Apps):
   - Webhook URL: the smee URL
   - Webhook secret: same as in `.env`
   - Permissions: Pull requests read & write, Contents read
   - Events: Pull request
3. Put the App ID in `.env`, generate a private key and save it as `github-app.pem` in the project root.
4. Install the app on a repo and open a PR. You should see `review needed: owner/repo#N@sha` in the logs.

Failed deliveries show up under the app's Advanced tab, where you can redeliver them.

## Roadmap

- [x] Webhook receiver
- [ ] First review: diff → LLM → PR comment
- [ ] Redis queue, worker, Postgres, retries
- [ ] Hunk parsing, file filters, structured output, line comments
- [ ] Repo context with embeddings
- [ ] Evaluation on planted bugs
- [ ] Rate limits, cost tracking, CI
- [ ] Dashboard and deployment
