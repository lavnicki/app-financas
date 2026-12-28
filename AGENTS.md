<!-- fabrica: v0.1.4 -->
# Rules common to every product of the factory

## Rules you NEVER break

1. Never read, create, print or ask for secrets, a real `.env`, credentials or real user data.
2. Do not turn off or loosen gates, security/isolation tests or permissions.
3. Do not change acceptance tests to make them pass: change the spec first.
4. Logs never contain personal or financial data.
5. Change only the files listed in the task. If you need another one, stop and ask.
6. One task per PR, with `Task:`, `Builder:` and `Cycle:` filled in.

## SDD flow

- Specs live in `specs/<feature>/` (`spec.md`, `design.md`, `tasks.md`).
- Commits and the PR reference `T-xx` (task) and `R*` (requirement).
- Everything is written in English: docs, code comments, commits, PRs and issues. The app interface is in Portuguese.

## Product rules

1. All database access goes through `finapp.db` and `user_session(user_id)` (ADR-02). No other module opens a connection.
2. Never turn off RLS or the tests of isolation between users.
3. Only `providers/pluggy.py` talks to Pluggy and only `notify/resend.py` sends e-mail.
4. `rules/` is pure: no I/O, no database, no network, no implicit clock (the date comes in as a parameter).

## Code map

| Path (`src/finapp/`) | Responsibility | Requirements |
|---|---|---|
| `web/` | FastAPI: routes, Jinja2 templates, HTMX. Validates the IAP JWT, resolves the user and opens the transaction with `app.user_id` | R6–R22 |
| `web/csrf.py` | Refuses a state-changing method coming from another site | R19 |
| `web/auth.py` | Verifies `x-goog-iap-jwt-assertion` (audience = IAP backend), maps e-mail → `users.id`. E-mail not in the table → 403 | R18, R22, NF14 |
| `db/` | **Only** access to the database: `psycopg` pool, `user_session(user_id)` (transaction + `SET LOCAL`), repositories per aggregate | NF17, R19 |
| `db/migrations/*.sql` | Versioned schema in plain, numbered SQL, with RLS on every table | NF17 |
| `providers/base.py` | `DataProvider` interface (Protocol) and neutral Pydantic models (`ProviderAccount`, `ProviderTransaction`, `ProviderBill`, `ProviderLoan`) | NF1 |
| `providers/pluggy.py` | **Only** module that talks to Pluggy (httpx). Converts Pluggy JSON → neutral models | R1–R4, NF1 |
| `providers/shape.py` | Shape of the provider's data, without values (A-T8) | RK2 |
| `providers/fake.py` | Fictitious provider with JSON fixtures (`tests/fixtures/pluggy/`). Used in tests and in local mode | G2, NF18 |
| `sync/runner.py` | Orchestrates a run: users → connections → fetch → write raw → normalize → rules → alerts | R2–R5, NF6 |
| `sync/accounts.py`, `derive.py`, `internal.py`, `purchases.py`, `seed.py` | Steps of the run: bills and loans; derived fields and category; internal movements; installment purchases; default categories | R2, R4, R6–R9, R14 |
| `rules/merchant.py` | Description normalization → `merchant_norm` (pure) | R7 |
| `rules/categorize.py` | Decision order for the category (pure) | R6, R7 |
| `rules/internal.py` | Detection of bill payments and transfers between own accounts (pure) | R8, NF9 |
| `rules/installments.py` | Competence month and grouping of installments (pure) | R9, R12 |
| `rules/spending.py` | Spending by category and by day (pure) | R13 |
| `rules/networth.py` | Net balance (pure) | R14 |
| `rules/commitments.py` | Installments still to pay and next card bill (pure) | R12, R14 |
| `rules/report.py` | Report for the month: M1, M2 and reconciliation (pure) | R7, R13, NF10 |
| `rules/budget.py` | **E2, does not exist yet.** Spending × cap, alert thresholds (pure) | R10, R11 |
| `rules/recurring.py` | **E2, does not exist yet.** Suggestion of recurring payments (pure) | R16 |
| `rules/forecast.py` | **E2, does not exist yet.** Balance forecast for the month (pure) | R17 |
| `notify/resend.py` | **Only** module that sends e-mail | R5, R11 |
| `notify/alerts.py` | Decides what to send and writes to `alert_log` (no repeats) | R5, R11, NF20 |
| `users.py`, `db/admin.py` | User management through the CLI: invite and list (deletion and export belong to E3) | R18, R21 |
| `backup.py` | Weekly `pg_dump` to the backup bucket | RK3 |
| `logging.py` | Structured logs. The filter only checks the characters of the message and the keys of `extra`; using a fixed message, without data, is the caller's obligation | NF15 |
| `cli.py` | `finapp sync`, `migrate`, `serve`, `dev` (local mode with the fake provider), `user invite/list`, `report`, `dump-shape`, `backup` | R18, R21 |
| `infra/` (root) | Terraform: project, APIs, SAs, WIF, Cloud Run service + jobs, Scheduler, secrets (containers only), IAP, budget | ADR-01, ADR-10 |

## Commands

- `python scripts/check.py`: ruff, mypy and pytest (the same CI runs).
- `finapp migrate`: applies the migrations in `src/finapp/db/migrations/`.
- `finapp dev`: starts the local app with the fictitious provider (no real Pluggy).
