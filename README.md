# finapp

A read-only personal finance web app: it imports accounts, cards and loans through Open Finance (Meu Pluggy), categorizes spending and shows how much is left after the next card bill. It is built by AI agents with [`fabrica`](https://github.com/lavnicki/fabrica), from the specs in `specs/app-financas/`.

**Status (2026-12-24):** E1 (the core) is live for one user, the owner. Acceptance with a full real month (A-T26) is still missing. What is open is detailed in [`HANDOFF.md`](HANDOFF.md).

The repository is public, but the data is not: everything here is fictitious. Project ids, e-mails, passwords and keys live in Secret Manager and in GitHub secrets.

## What the app does

The interface is in Portuguese; the screen names below are the ones the app shows.

| Screen | What it shows |
|---|---|
| Início (Home) | How much is left after the next card bill, the net balance and each account with the date of its last update |
| Gastos (Spending) | The month's total by purchase date, categories, transactions and a comparison between months; lets you correct a category |
| Parcelas (Installments) | What is already committed in the next card bills, by month and by purchase |
| Conexões (Connections) | Connected banks, last sync and failures |
| Categorias (Categories) | Create, rename, merge and archive |
| Relatório (Report, `/relatorio`) | Month closing by competence month, to check against the card bill |

Budgets, budget alerts, recurring payments and the balance forecast belong to E2; guests and the household group belong to E3. None of that exists yet.

## How it works

```mermaid
flowchart LR
    B[Browser] --> IAP[IAP<br/>Google login] --> WEB[finapp-web<br/>FastAPI + Jinja2 + HTMX]
    SCH[Cloud Scheduler<br/>4x a day] --> SYNC[finapp-sync]
    PL[Pluggy] --> SYNC
    SYNC --> PG[(Supabase Postgres<br/>forced RLS)]
    WEB --> PG
    SYNC -. connection failure .-> RS[Resend<br/>e-mail]
    BKP[finapp-backup<br/>weekly] --> GCS[(Cloud Storage)]
    PG --> BKP
```

- **One package, one image:** the web app and the jobs (`finapp-sync`, `finapp-migrate`, `finapp-backup`) run the same image on Cloud Run.
- **Isolation in the database:** every user table has forced RLS, and a test per table is mandatory in CI.
- **Pure rules:** `src/finapp/rules/` has no I/O and no clock; the date comes in as a parameter.
- **Idempotent run:** repeating the sync does not change the result or undo a correction made by the user.
- **Deploy:** migration, canary revision without traffic, smoke test and only then 100% of the traffic, with the owner's approval.

## Run locally

You need Python 3.12 and Docker. No external account is needed: local mode uses a fictitious provider.

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
docker compose up -d db          # Postgres on 127.0.0.1:5433
export FINAPP_DB_URL=postgresql://finapp:finapp@127.0.0.1:5433/finapp
finapp dev
```

In PowerShell, use `$env:FINAPP_DB_URL = "..."`. The user and password `finapp` are fictitious and only valid for that database.

- `finapp dev` applies the migrations, loads the fictitious data and shows the URL and the `X-Dev-User` header that identifies the local user. It only accepts a Postgres on `localhost`.
- The app reads its configuration **only from environment variables** `FINAPP_*` (or from files in `FINAPP_SECRETS_DIR`) and does **not** load a `.env`. The names are in `.env.example`.
- Without `FINAPP_ENV`, `prod` applies, and `finapp sync --provider fake` is refused (use `dev` or `test`). `finapp dev` sets `dev` by itself.
- The fixtures come from `tests/fixtures/pluggy/`. Outside the repository, point `FINAPP_FIXTURES_DIR` to their directory.
- `docker compose down` stops the database (the data stays in the volume); `docker compose exec db psql -U finapp` opens `psql`.

## Commands

| Command | Use |
|---|---|
| `finapp dev` | Local app with fictitious data |
| `finapp serve` | Web server (the image's) |
| `finapp migrate` | Applies the pending migrations |
| `finapp sync [--connection <id>] [--provider fake\|pluggy]` | One sync run |
| `finapp report --month YYYY-MM --user <e-mail>` | Report for the month |
| `finapp user invite <e-mail> [--owner]`, `finapp user list` | Users |
| `finapp dump-shape --item <id>` | Writes to `dump-shape/` only the shape (keys and types) of the Pluggy data, without values and without a database |
| `finapp backup` | `pg_dump` to the backup bucket |

## Checks

```
python scripts/check.py
```

Runs ruff (lint and format), mypy and pytest with coverage, like the `quality` job in CI. The tests in `tests/db/` only run with `FINAPP_DB_URL` set; with `FINAPP_REQUIRE_DB=1`, a missing database becomes an error. On Windows, use `127.0.0.1` in the URL: `localhost` tries IPv6 on every connection and makes the suite much slower.

## Documentation

| File | Contents |
|---|---|
| [`HANDOFF.md`](HANDOFF.md) | Current state, pending items and next step |
| [`specs/app-financas/`](specs/app-financas/) | Requirements (`spec.md`), design and ADRs (`design.md`) and tasks (`tasks.md`) |
| [`AGENTS.md`](AGENTS.md) | Rules and code map for agents |
| [`docs/bootstrap.md`](docs/bootstrap.md) | Create the production environment from scratch |
| [`docs/deploy.md`](docs/deploy.md) | Deploy and rollback |
| [`docs/backup.md`](docs/backup.md) | Backup and restore |
| [`infra/README.md`](infra/README.md) | Terraform |
| [`.fabrica/levels.md`](.fabrica/levels.md) | Autonomy level of the agents in this product |
