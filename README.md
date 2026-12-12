# AI Engineering on a HR System

Course code for StudyEasy's *AI Engineering on a HR System*. We take a real open-source HR
system, Horilla, and add an AI assistant to it step by step: first rules, then Claude.

```text
.
├── horilla-hr/      Horilla HR 2.4.0 (Django) in Docker, port 8000, plus northwind_seed.py
├── hr-assistant/    FastAPI service behind Horilla's AI button, port 8100
├── independent-evaluator/  marks the assistant; its check, release-gate, guards main
├── docs/            architecture page and prompts.md (the source)
├── prompts.html     the phase prompts with Copy buttons: open in a browser
└── prompts.pdf      the same prompts as a PDF
```

## 1. Run Horilla

Needs Docker Desktop.

```powershell
cd horilla-hr
docker compose up -d --build
```

Open http://localhost:8000, click **Initialize Database**, enter the init password from
`docker-compose.yml` (`DB_INIT_PASSWORD`), and create your admin and company.

## 2. Load the Northwind sample data

```powershell
docker compose exec -T web sh -c "python manage.py shell < northwind_seed.py"
```

It creates 9 synthetic people in two companies, leave policies, weekends and holidays.
Every login uses the local test password `Northwind@2026`, for example
`maya@northwind.example` (12 of 18 Annual Leave days left). Safe to run again.

## 3. Run the assistant

Needs [uv](https://docs.astral.sh/uv/).

```powershell
cd hr-assistant
copy .env.example .env      # fill it in by hand, never commit it
uv sync
uv run uvicorn app.main:app --reload --port 8100
```

http://localhost:8100/health shows `{"status":"ok"}`. Then open `prompts.html` and copy each prompt into Claude Code, in order.

## About the Horilla copy

`horilla-hr/` is a copy of [horilla/horilla-hr](https://github.com/horilla/horilla-hr) at
release 2.4.0 (commit `6c15617b8`), under its own licence (LGPL-2.1, see
`horilla-hr/LICENSE`). The course changes it in later steps (the `ai_assistant` app).
All people in the sample data are made up; the passwords are for local testing only.
