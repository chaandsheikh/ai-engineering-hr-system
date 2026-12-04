# hr-assistant

The FastAPI service behind Horilla's AI button. Horilla's bridge calls it on port 8100;
the browser never calls it directly, and the Claude API key stays here.

## Run

```powershell
copy .env.example .env      # then fill it in by hand
uv sync
uv run uvicorn app.main:app --reload --port 8100
```

Check: http://localhost:8100/health shows `{"status":"ok"}`.

## Layout

```text
app/
  main.py              app factory, routers, request-id middleware
  api/routes/          controllers: health.py, chat.py (POST /v1/chat)
  schemas/             Pydantic request and response models
  services/            business logic: intent_service.py, reply_service.py
  clients/horilla.py   async httpx client for the Horilla API
  core/config.py       settings from .env (pydantic-settings)
  core/security.py     checks the X-Assistant-Secret header
  core/logging.py      JSON logs with a request id
tests/                 pytest, Horilla calls mocked with respx
```

## Test

```powershell
uv run pytest
uv run ruff check .
```
