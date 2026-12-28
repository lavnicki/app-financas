# Personal finance app — Design

> SDD Phase 3: **how** to meet `spec.md`.
> Reuses patterns already proven in `linkedin-job-agent` (Cloud Run + IAP, Cloud Run Job + Scheduler, Terraform with keyless WIF, CI gates) and `roadmap-site` (Jinja2, *fail-closed* pipeline).
> The job-agent's ADRs are cited as `JA-ADR-NNNN`.

## Overview

```mermaid
flowchart LR
    subgraph User["Users (phone / PC)"]
        B[Browser]
    end
    subgraph GCP["GCP — dedicated project finapp"]
        IAP[IAP<br/>Google login + 2FA]
        APP[Cloud Run service<br/>finapp-web<br/>FastAPI + Jinja2 + HTMX]
        SCH[Cloud Scheduler<br/>4x a day]
        JOB[Cloud Run Job<br/>finapp-sync]
        MIG[Cloud Run Job<br/>finapp-migrate]
        SM[(Secret Manager<br/>Pluggy, DB, Resend)]
        BKP[Cloud Run Job<br/>finapp-backup<br/>weekly]
        GCS[(Cloud Storage<br/>dumps)]
        BUD[Budget alert<br/>R$ 6]
    end
    subgraph SB["Supabase (free)"]
        PG[(Postgres<br/>RLS by app.user_id<br/>Data API off)]
    end
    PL[Meu Pluggy / Pluggy API<br/>updates once a day]
    RS[Resend<br/>e-mail]
    GH[GitHub Actions<br/>CI + deploy through WIF]

    B --> IAP --> APP
    APP -- SET LOCAL app.user_id --> PG
    APP -- connect token / widget --> PL
    SCH --> JOB
    JOB -- per user --> PL
    JOB -- upsert + categorize + alerts --> PG
    JOB --> RS
    GH -- build, migrate, deploy --> MIG & APP & JOB & BKP
    MIG --> PG
    SCH --> BKP
    PG -- pg_dump --> BKP --> GCS
    SM -. mounted at runtime .-> APP & JOB & MIG & BKP
```

**Central idea:** a single Python package (`finapp`) with four entry points: the web app and the sync, migration and backup jobs. Every business rule (categorization, internal movement, installments, budget, alerts) is **pure** (no I/O) and tested separately. Each external destination has a single module: `providers/pluggy.py` (Pluggy), `notify/resend.py` (e-mail), `web/auth.py` (IAP certificates) and `backup.py` (service account token and Cloud Storage). Database access goes through `db/`; the exception is `backup.py`, which calls `pg_dump` with the read-only `finapp_backup` role.

## Components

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
| `logging.py` | Structured logs. The filter checks the characters of the message and the keys and values of `extra` (type and format); using a fixed message, without data, is the caller's obligation | NF15 |
| `cli.py` | `finapp sync`, `migrate`, `serve`, `dev` (local mode with the fake provider), `user invite/list`, `report`, `dump-shape`, `backup` | R18, R21 |
| `infra/` (root) | Terraform: project, APIs, SAs, WIF, Cloud Run service + jobs, Scheduler, secrets (containers only), IAP, budget | ADR-01, ADR-10 |

## Data model (Postgres)

Every user table has `user_id uuid not null`, **RLS enabled and forced** (`FORCE ROW LEVEL SECURITY`), and the base policy is this one:

```sql
using (user_id = nullif(current_setting('app.user_id', true), '')::uuid)
```

The shareable tables (`accounts`, `transactions`, `bills`, `budgets`) also have a read policy through `shares` ("household" group, R20). Amounts in `numeric(14,2)`, dates in `date`, instants in `timestamptz`.

| Table | Main columns | Notes |
|---|---|---|
| `users` | `id uuid pk`, `email citext unique`, `display_name`, `role` (`owner`/`member`), `consent_at`, `created_at` | No RLS by `user_id`: the app only reads its own row through the function `current_user_row()` |
| `households` | `id`, `created_at` | "Household" group (max. 2 members, by constraint/trigger) |
| `household_members` | `household_id`, `user_id`, `joined_at` | composite pk |
| `shares` | `id`, `user_id` (owner), `household_id`, `resource_type` (`account`/`budget`), `resource_id` | Selective sharing (R20) |
| `connections` | `id`, `user_id`, `provider` (`pluggy`), `provider_item_id`, `institution`, `status`, `provider_updated_at` (the item's date at the last successful import), `last_success_at`, `last_error`, `error_since` (start of the error episode, 0003), `error_notified_at` | unique (`user_id`, `provider_item_id`) (0003). `provider_item_id` is sensitive: it never goes to logs |
| `accounts` | `id`, `user_id`, `connection_id`, `provider_account_id`, `kind` (`checking`/`credit_card`/`loan`), `name`, `balance`, `credit_limit`, `balance_at`, `missing_since` (0003: the account did not come in the connection's last full listing; the run marks it after listing and the account's next upsert clears it) | unique (`connection_id`, `provider_account_id`) |
| `raw_records` | `id`, `user_id`, `connection_id`, `entity` (`transaction`/`bill`/`loan`/`account`), `provider_id`, `payload jsonb`, `fetched_at` | Raw layer (NF12). unique (`connection_id`, `entity`, `provider_id`), upsert |
| `transactions` | `id`, `user_id`, `account_id`, `provider_tx_id`, `date`, `amount` (negative = outflow), `description`, `merchant_norm`, `provider_category`, `status` (`pending`/`posted`), `bill_id`, `competence_month date`, `installment_no`, `installment_total`, `purchase_key`, `category_id`, `category_source` (`map`/`rule`/`user`/`default`/`installment`: inherited from another installment of the purchase, protected like `user` but outside M1's numerator; 0003), `user_category_id` and `user_category_seq` (the user's direct choice on this transaction, kept separate from the one in force, and the increasing order of direct edits, by sequence; only a direct edit advances it; 0005), `internal_kind` (null/`bill_payment`/`transfer`), `internal_source` (`auto`/`user`), `internal_pair_id`, `removed_at` | unique (`account_id`, `provider_tx_id`) → R4/NF8 |
| `bills` | `id`, `user_id`, `account_id`, `provider_bill_id`, `close_date`, `due_date`, `total_amount` | Reconciliation NF10. unique (`account_id`, `provider_bill_id`) |
| `loans` | `id`, `user_id`, `account_id`, `provider_loan_id`, `outstanding`, `installment_amount`, `installments_paid`, `installments_total`, `end_date`, `manual_overrides jsonb`, `missing_since` (0003, as in `accounts`) | R15 (missing fields are editable). unique (`account_id`, `provider_loan_id`) |
| `categories` | `id`, `user_id`, `name`, `is_default`, `default_key`, `merged_into`, `archived_at` | unique (`user_id`, lower(`name`)); unique (`user_id`, `default_key`): the default's key survives a rename; `merged_into` points to the target of a merge (0004) |
| `provider_category_map` | `provider_category`, `category_name`, `category_id`, `user_id` (null = global default) | Pluggy → app categories map. A user row points by `category_id` (0004); a global row, by name. In E1 the global map comes from the YAML with keys (A-T12) |
| `category_rules` | `id`, `user_id`, `merchant_norm`, `category_id`, `source_tx_id`, `created_at` | unique (`user_id`, `merchant_norm`) |
| `budgets` | `id`, `user_id`, `month date`, `category_id`, `amount`, `alerts_enabled` | unique (`user_id`, `month`, `category_id`) |
| `recurring` | `id`, `user_id`, `merchant_norm`, `typical_amount`, `day_of_month`, `status` (`suggested`/`confirmed`/`rejected`) | R16 |
| `alert_log` | `id`, `user_id`, `kind` (`budget_80`/`budget_100`/`connection_error`), `dedupe_key`, `sent_at` | unique (`user_id`, `kind`, `dedupe_key`) → NF20 |
| `sync_runs` | `id`, `started_at`, `finished_at`, `status`, `stats jsonb` | No financial data; only counts |

**Postgres roles:**
- `finapp_app` (LOGIN, `NOBYPASSRLS`, does not own the tables): used by the web app, with DML only on the app's tables.
- `finapp_sync` (LOGIN, `NOBYPASSRLS`, member of `finapp_app`; 0003): used only by the `finapp-sync` job. Besides the inherited DML, it is the only one that runs `finapp_sync_user_ids`.
- `finapp_migrator` (LOGIN, with `USAGE, CREATE` on `public`; owner of the app's tables and of `schema_migrations`, not of the `public` schema): used by the `finapp-migrate` job and, as an administrative exception, by `finapp user invite` (A-T30, one-off job). With forced RLS, the table owner also goes through the policies, so the backup (A-T27a/A-T27b) does not use this role: it uses `finapp_backup` (below). The bootstrap (A-T25) runs once with Supabase's administrator.
- `finapp_backup` (LOGIN, `BYPASSRLS`, only `SELECT` on the tables and sequences of `public`; created by the owner after the database bootstrap, A-T27b): used only by the `finapp-backup` job, with the dedicated SA `finapp-backup`, which reads only the secret `db-url-backup` and only creates objects in the backup bucket (57-day retention). It writes nothing and does not loosen the app's RLS.
- Supabase's `anon` and `authenticated` roles have **no grants at all**, and the Data API is turned off in the dashboard (ADR-02).
- `security definer` functions (the only reads outside `app.user_id`; owned by `finapp_migrator`, fixed `search_path`, no `EXECUTE` for `PUBLIC`): `finapp_user_by_email` (login, 0001; `finapp_app`) and `finapp_sync_user_ids` (ids for the sync run, 0003; only `finapp_sync`, so that a web session cannot enumerate users). Both return only ids.
- A migration that creates a role (0000, 0003) runs with the administrator in the bootstrap (A-T25); the `finapp-migrate` job (`finapp_migrator`, without `CREATEROLE`) only applies those that do not create a role.

## Flows

### Connect a bank (R1, R18)
1. The user clicks "Conectar". The backend creates a *connect token* at Pluggy and opens the Pluggy Connect widget with the **Meu Pluggy** connector (OAuth, once per bank).
2. The widget returns the `itemId`, and the backend writes `connections` for that `user_id`.
3. Investment accounts are ignored (R1). That connection's first sync runs in the job's next cycle, or right away through `finapp sync --connection <id>` triggered by the app as a Cloud Run Job execution.

### Sync run (`finapp-sync`, Scheduler 4x a day: 06h, 11h, 16h, 21h, America/Sao_Paulo)
For each user, in their own transaction with `app.user_id`, and for each connection:
1. `GET item`. If the status is a login/consent error → R5 (marks it, notifies once). It skips (cheap) only if there was already a success, there is no open error episode and the item's date is known and equal to the `provider_updated_at` written at the last success; when in doubt, it imports.
2. Fetches accounts, transactions (first time: 12 months; afterwards: since `last_success_at − 10 days` of overlap), bills and loans.
3. Upsert into `raw_records` and normalization → upsert into `accounts`/`transactions`/`bills`/`loans` (key = the provider's id). Transactions that disappeared from the provider get `removed_at` (reversal, R4).
4. Pure rules in order: `merchant` → `installments` (competence month) → `internal` (pairs) → `categorize` → `recurring` (suggestions).
5. `notify/alerts`: budget thresholds for the current month and connection errors → e-mails without repeats.
6. Updates `last_success_at`. A failure in one connection does **not** interrupt the others (log + `last_error`).

After the connections, once per user: (a) it creates the missing default categories and takes out of `Outros` what now has a category of its own (A-T33), in a savepoint: a failure here is recorded as an event, without data, and does not interrupt the run; (b) it redoes the internal marks (A-T13i), if any connection was imported or if (a) moved something.

The run is **idempotent**: repeating it does not change the result. A user's categorization (run, manual correction with reapplication, and merge) is serialized by a transactional lock per user (`categories.lock_categorization`; merging categories takes it too), taken before any read of rules, maps or purchase keys. User edits (`category_source='user'` or `'installment'`, `internal_source='user'`) are never overwritten by an automatic decision of the run. Single exception (R9): whenever a transaction enters, leaves or changes installment purchase (including a posting that loses or changes the key, one that changes only the installment number within the same key, removal and reactivation: any change of `purchase_key`, `installment_no` or `removed_at`), the run calls, if it left a key, `purchases.detach_from_purchase` (a `user` one goes back to its own stored choice; an `installment` one is left without a category) and, only after writing the account's whole batch (the order of the batch does not change the result), `purchases.reconcile_purchase` once for each affected key (new and previous), over the final group, without checking the sources first; only **active** installments take part; if there is a `user` installment, it applies the user's latest direct edit (highest `user_category_seq`) to all installments, with the installments locked before the read: the `user` ones stay `user` (only those edited directly count in M1) and the others become `installment` (outside M1). If the key is ambiguous (two distinct purchases with the same estimated key: two rows, active or reversed, with the same key and the same installment number) or no active `user` installment remains, nothing is propagated: each `user` one goes back to its stored choice and the inherited ones go back to the automatic category and source they had before inheriting (stored in 0005) or, without them, are left without a category and are decided again in the same run; those released with a competence month in the current month or later receive the rule in force (the `reapply` range), and those of closed months keep the restored classification.

### Web request
IAP → `auth.py` validates the JWT → `users` by e-mail → `with db.user_session(user.id)` (`BEGIN; SET LOCAL app.user_id = …`) → repository → template.

## Business rules (pure)

### Merchant normalization (`merchant_norm`)
Upper case, no accents, removes acquirer/wallet prefixes (`PAG*`, `MP*`, `PG *`, `IFD*`, `PIX `, `EC *`…, list in `config/merchant_prefixes.yaml`), removes the installment suffix (`PARC 03/12`, `3/12`), dates, numbers with ≥ 4 digits and repeated spaces. Example: `"PAG*JoaoRestaurante 03/12"` → `"JOAORESTAURANTE"`.

### Category (ADR-05)
Order: (1) `category_source` `user` (manual) or `installment` (inherited from another installment) → keeps it; (2) the user's rule by exact `merchant_norm`; (3) the user's `provider_category_map`, then the global one, in both without telling upper from lower case (A-T40); (4) `Outros`. Correcting a transaction creates/updates the rule (`merchant_norm` → category) and reapplies the rule to the **future transactions and to the unedited ones of the current month**. Installments of the same purchase (`purchase_key`) receive the same category (R9).
- The names of the global map come from Pluggy's public guide, and the API writes some of them differently (upper case, spelling): a different case matches, and a different spelling enters the map as one more line. A transaction whose category is not in the map stays in `Outros` with source `default`; when the map starts to cover it, the run moves it, in any month (A-T40). Accepted risk: the detection of internal movements and the report still compare the exact text ("Same person transfer", "Credit card payment"), which are the spellings seen in the API.
- `Outros` is left for what the bank did not classify and for the few categories without an equivalent (A-T33). Pix, TED, DOC and the other transfers go to "Pix e transferências"; payment slips (boleto), to "Boletos"; loans and financing without a more specific target, to "Financiamentos"; services in general and insurance without a more specific target, to "Serviços".
- New default category: `ensure_defaults` creates, for those who already have the defaults, only the missing **keys** (a renamed, archived or merged one has its key and does not come back). The run then moves, in any month, the transactions with source `map` that are in the category of the key `outros` itself and whose provider category now points to one of the new keys, and those with source `default` whose provider category the map now covers, with any key but the fallback (A-T40); the source becomes or stays `map`. These two moves are the only exception to "the category of a closed month does not change": they correct a classification made by the app, not a user's choice. They do not read the user's rules: a rule only reaches the current month and the following ones (R7), so a closed month gets the map's category even if the store has a rule since then. Sources `user`, `installment` and `rule`, and a provider category that is in the user's map, stay as they are.

### Internal movement (ADR-06)
- **Bill payment:** outflow from the same user's checking account with |amount| = `total_amount` of one of the user's card bills (tolerance R$ 0.00) and date between `due_date − 10` and `due_date + 3` days; **or** a provider category of the "card payment" type. Partial payment: matches the bill by the date range + provider category.
- **Transfer:** outflow in one of the user's accounts and inflow of the same |amount| in another account of the **same** user, within 3 days, still unpaired → `internal_pair_id`.
- **Transfer to oneself:** checking account transaction, outflow or inflow, with the provider category "Same person transfer" (and the Cash, PIX and TED variants) → `transfer`, with a null `internal_pair_id` if the other end was not found (A-T33). Bill payment and pair come first. Like the other automatic marks, it applies to the whole history and does not depend on the category, even one corrected by hand.
- The card side (the "payment received" credit) is also marked as internal.
- An undo (`internal_source='user'`, `internal_kind=null`) is never marked again.

### Installments and competence month (ADR-07)
- Card: `competence_month` = month of the bill (`bill_id` → `due_date`). If the bill does not exist yet (no `bill_id`, or a reserved bill without `due_date`), it is estimated (A-T35) from the account's **reference bill**, the listed one with the latest `due_date`: its due date is shifted by whole months to the first one whose closing falls on or after the purchase's `date` (a purchase on the closing day stays in the bill that closes). The distance between closing and due date is the reference bill's; without a `close_date`, or with one after the due date, it is 10 days, as in A-T34. Without any bill with a due date, the month of `date`. The run redoes the estimate of the account's transactions still without a bill after writing its bills, also outside the fetch window. `bill_due` always beats the estimate.
- Checking account: month of `date`.
- The competence month serves reconciliation (report, M2, NF10) and the installments. The Início and Gastos screens use the posting's `date` (owner's decision, 2026-12-23): by competence month, the current month added the bill due in it to the purchases still without a bill.
- **Spending date of an installment** (A-T38; owner's decision, 2026-12-28): real banks date the 1st and the 2nd installments in the same month, or skip a month between a posted and a pending one, so an installment's own `date` does not say its month. On the Início and Gastos screens, installment `k` counts on the `date` of the purchase's lowest-numbered active installment + (`k` − that number) months, with the day capped at the end of the month; purchases are grouped as in "Grouping into purchases". If the 1st installment is not in the history, the count starts from the first one that is. Accepted risks: in that case, if the bank also repeats the purchase date in all of them, they count too early; and the reversal of the lowest-numbered one can move the others. Nothing is stored, and the list keeps showing the bank's `date`.
- Reapplying a correction (R7) still cuts by competence month, from the current month on. So correcting in December also changes, on November's screen, the purchase from the same merchant that is in December's bill; purchases in bills due in earlier months do not change (one due earlier in the current month still does).
- `purchase_key` = hash(`account_id`, `merchant_norm`, installment amount, `installment_total`, estimated date of the 1st installment with the day capped at 28). Alone, it only holds together the installments the bank dates month by month on the same day; so, after writing the account's postings and bills, the run groups the card's active installments as in "Grouping into purchases" and gives all of a purchase the key of its lowest-numbered one (A-T39). It covers every active installment, also outside the fetch window, so what is already stored is corrected in the next run that imports the connection (one the run skips because nothing changed waits for it). A reversed installment leaves the group: a **pending** one is left without a key, because the bank withdraws it when it posts the installment with another id, and with the key it would make the purchase ambiguous; a **posted** one goes back to its own key, computed from its own `date`, and still counts for the ambiguity (it can be an equal purchase that comes back). This also covers those reversed before; the changes follow the exception of R9 in "Sync run". Two equal purchases whose lowest-numbered installments have the same number and date keep the same key, and an equal number in the same key is still ambiguous: nothing propagates.
- Future installments (R12): the provider usually brings only the installments already posted. The future ones are **projected** from `installment_no`/`installment_total` and are not written as transactions.

### Installments still to pay and next card bill (A-T34; R12, R14)
In Open Finance, the card's `balance` is the **used limit** (Pluggy docs, "Accounts"), which includes installments not billed yet; and future installments may come as `PENDING` postings ("Transactions"). That is why the rules hold with or without them in the list.
- **Usable bills:** the calendar only uses bills with a `due_date`; the amount also requires `total_amount`. A provisional one (without `due_date`) counts as if the posting had no bill; one that has a due date and no total enters the calendar and has its amount estimated.
- **Paid bill:** the credit does not say which bill it belongs to, so the rule is conservative: when in doubt, the bill stays open. The queue is the last bill already due and those due on or after today, in order of due date. The card's active, posted (`posted`) `bill_payment` credits, dated from the closing of the first bill in the queue (without that date, 10 days before its due date) up to today, are deducted from the queue in that order; so a late payment of the previous bill does not settle the next one. A bill without `total_amount` stays open and ends the deduction: any credit left over does not pass to the following ones. A bill is paid when nothing remains of it. Only the credit on the card counts: while only the checking account's debit has appeared, the card's `balance` does not reflect it either, and the net balance already counts both (accepted risk, lasts until the bank's next update).
- **Month of the next bill** (`proxima`): that of the first listed bill with `due_date >= today` that is not paid. If all are paid, the month after that of the last one. With none, it repeats the due day of the last listed bill (the next one on or after today); with no bill at all, the month after today's.
- **Month of a posting without a bill** (`aberta`): the month after that of the last listed bill due on or after today; without one, `proxima`.
- **Grouping into purchases:** the installment's own `date` and amount are not enough: the bank may repeat the purchase date in all installments, date two of them in the same month or put the rounding difference in a single one. The Início and Gastos screens (A-T38) and `purchase_key` (A-T39) use the same grouping. Postings can belong to the same purchase when they have the same card, `merchant_norm` and total number of installments, different installment numbers and amounts that differ by up to 1 cent per installment. Among those, with "start" = the month minus (number − 1) months, what links them is, from the strongest to the weakest (A-T37): (1) the same start by the month of the **bill**, when both are in one; (2) the same date, or the same start by `date`; (3) starts at most one month apart, by the bill or by `date`, because banks date the 1st and the 2nd installments in the same month, skip a month before the pending ones, or charge two installments in one bill. The installments of one number are placed together, each in a different purchase: a weaker link only places what the stronger ones left out, but, to make room, it can move one already placed to another purchase it also links to, except one placed by the bill, which only moves along another bill link. So the order of the links never creates a purchase that was not needed: a pending installment that skips a month can link to the next month's equal purchase first, and goes back to its own when that one's installment needs the place. (1) and (3) compare with any installment already in the purchase; (2), with its first and, for the start, also its last. A repeated number is another purchase, so two equal purchases count twice. Accepted risk: two equal purchases of nearby months, or posted with the same date, can mix when the history leaves out the beginning of one of them or no installment number appears in both.
- **Purchase calendar:** each purchase has an anchor: the highest-numbered installment already in a bill (month of the due date) or, with none, the lowest-numbered one without a bill (month `aberta`). The projected amount of every installment is the anchor's, so it does not depend on the others being in the list (the difference of cents is accepted). Installment `k` falls in anchor + (`k` − anchor's number) months. The posting's `date` does not enter the calculation, because there are banks that repeat the purchase date in all installments.
- **Still to pay:** the installments with month >= `proxima`. An already billed purchase whose anchor falls before the month preceding `proxima` is ignored, whether or not there are future installments in the list: the following one should already be in a bill (cancelled, paid early or incomplete).
- **Amount of the next bill**, with `debt` = `max(balance, 0)`: (a) if the `proxima` bill is listed with a total, `min(what remains of it, debt)`; (b) otherwise, the estimate `debt` − installments still to pay with a month after `proxima`, marked as estimated; if those installments exceed the debt, the bank does not include them in the `balance`, and the bill is the whole debt.
- **Left after the bill** = checking accounts + card credit balances (`max(−balance, 0)`) − next bills. **Following bills** = sum, per card, of `debt` − next bill; it includes one-off purchases of the open bill, so it is not only installments. Left − following bills − loans = net balance (R14), always.

### Budget and alerts
The month's spending per category = sum of `amount < 0` with `internal_kind is null`, `removed_at is null`, spending date in the month (as in Gastos, R9 and R13). The alerts use `dedupe_key = '<category>:<YYYY-MM>'` for 80% and 100%.

### Forecast for the month (R17)
Current balance of the checking accounts − confirmed recurring items that have not happened yet this month − bills due by the end of the month and not paid yet − the loan installment if due in the month. The result shows the items that make up the calculation.

## Front-end (ADR-08)
Jinja2 + HTMX, with responsive *classless* CSS (Pico.css, served locally, no CDN). The charts are SVG generated on the server, without JS. No `innerHTML` with user data: Jinja's escaping stays on and the CSP is strict. Screens: **Início** (what is left after the bill, net balance and accounts), **Gastos** (month, categories, transactions, correct), **Parcelas** (by month and by purchase), **Conexões**, **Categorias** and the month's report (`/relatorio`). Planned: **Orçamento** (budget) and **Futuro** (future: loan, recurring items, forecast), in E2; **Casa** (household) and **Conta** (account: export/delete), in E3.

### Visual (chosen by the owner on 2026-12-23, option D)
Almost black blue with cyan, from the same family as the owner's roadmap site, without copying it. Numbers in the system's monospaced font (no downloaded font). The colors live in variables in `app.css`, which redefines Pico's; no fixed color in the templates. Debt and error in coral, always with a sign or text next to it (never color alone).

- **Themes:** dark (default) and light. The header button switches and stores the choice in `localStorage` (`tema`), only on the device. `tema.js` runs before painting, so the page does not flicker. Without JS, dark applies and the button does not appear.
- **Buttons:** the size of their text and rounded, never blocks as wide as the screen.
- **CSP:** no `style=` or `<style>`: bar widths come from `<progress>` or from SVG attributes.

## Quality and tests (gates)
| Gate | How |
|---|---|
| Lint/format/types | `ruff check`, `ruff format --check`, `mypy --strict` (as in the job-agent) |
| Unit | `pytest` with coverage **≥ 95% in `rules/`** (pure) and ≥ 80% overall |
| Isolation (R19/NF17) | Integration tests against **Postgres 16 in a container in CI** with the migrations applied: two users + group; for **each table**, check that `finapp_app` with `app.user_id = A` does not read/write B's rows and that, without `app.user_id`, it reads nothing. A new table without a test makes CI fail (the test lists the schema's tables) |
| Provider contract (G2) | Fictitious JSON fixtures in Pluggy's format → `providers/pluggy.py` converts → neutral models. Never with real data |
| Reconciliation (NF10) | Test with a bill fixture: sum of the postings = `total_amount` |
| No personal data | Same step as the job-agent (`git ls-files` + regex), plus the ban on `*.json` outside `tests/fixtures/` and `config/` |
| Dependencies | `pip-audit` |
| Terraform | `fmt -check`, `validate`, plan on the PR (summary without values, as in roadmap-site) |

## Observability
- Structured JSON logs in Cloud Logging, **without** amounts, transaction descriptions, e-mails or provider ids (the caller's rule: fixed message, no data; the log filter, which is tested, checks the characters of the message and the keys and values of `extra`, but does not recognize a piece of data written in the message, so it does not guarantee this on its own).
- `sync_runs` with counts. The **Conexões** screen shows the last sync per connection (R3/R5).
- Cloud Monitoring alert (free) for a failure of the `finapp-sync` job or no successful execution within 26 h → e-mail to the owner.

## Security and governance
- **Dedicated GCP project** `finapp-*` (ADR-01), with a budget of R$ 6 per month (about US$ 1; the billing account is in BRL) and an alert.
- **Access:** IAP with its own OAuth client (created by hand, as in JA-ADR-0022), *External* audience in test mode with the guests as *test users*, and `roles/iap.httpsResourceAccessor` per invited e-mail. The app also validates the JWT and checks `users`.
- **Secrets** in Secret Manager, mounted at runtime: `pluggy-client-id`, `pluggy-client-secret`, `db-url-app`, `db-url-sync`, `db-url-migrator`, `db-url-backup`, `resend-api-key`. Terraform creates only the containers; the values are set by the owner by hand (JA-ADR-0017). **Agents never receive these values.**
- **Keyless CI/CD:** WIF tied to the repository and to `main` (deploy/apply). PRs only run tests, with a local Postgres and fictitious data.
- **Database:** mandatory TLS, forced RLS, `finapp_app` without BYPASSRLS, Supabase's Data API off, `anon`/`authenticated` without grants.
- **Minimum LGPD (R21; E3, does not exist yet):** consent term on first entry (version written to `users.consent_at`). `finapp user export` and an export screen (CSV). Deletion removes the user's rows in cascade and revokes the connections at Pluggy (`DELETE item`).

## Cost estimate (30 days, up to 10 users)
| Item | Use | Cost |
|---|---|---|
| Cloud Run service | A few hundred requests/day, scales to zero | Free tier |
| Cloud Run Jobs | 4 executions/day × ~1 min + migrations + weekly backup | Free tier |
| Cloud Scheduler | 2 jobs (sync and backup) | Free (3 free jobs) |
| Secret Manager | 7 secrets, few accesses | ~US$ 0 |
| Artifact Registry | 1 image (< 0.5 GB) | Free tier |
| Supabase | < 50 MB of data | Free (project kept active by the daily job) |
| Resend | < 100 e-mails/month | Free |
| **Total** | | **≈ US$ 0**, with an alert at R$ 6 (about US$ 1) |

## ADRs

### ADR-01: Hosting on Cloud Run behind IAP, in a dedicated GCP project
- **Context:** the app is responsive web, with 5–10 users, 2FA and cost ≈ 0. The owner already runs this pattern in the job-agent (JA-ADR-0022).
- **Options:** Vercel + Supabase Auth; Cloud Run + IAP; Cloud Run + own login.
- **Decision:** Cloud Run (`min=0`, `max=1`, billing per request, `us-east1`) behind IAP, without a load balancer, in a **new GCP project** just for the app.
- **Consequences:** there are no passwords in the app and the 2FA is Google's (required from the owner, recommended to guests). Every guest needs a Google account and manual registration as a *test user* in IAP and in the `users` table. There is a cold start of a few seconds and a manual bootstrap (OAuth client) per project.

### ADR-02: Supabase Postgres with RLS through `app.user_id`
- **Context:** financial data of several people, with isolation required at the data level (NF17). The login is IAP's, not Supabase Auth's.
- **Options:** SQLite on GCS (JA-ADR-0023), with isolation only in the code; Supabase with RLS by `auth.uid()`; Supabase with RLS by session variable.
- **Decision:** Supabase Postgres (free tier, region `us-east-1`). The app connects through the pooler in *transaction* mode, with the `finapp_app` role (`NOBYPASSRLS`). Every transaction does `SET LOCAL app.user_id`. RLS is enabled **and forced** on every user table. The Data API is off and `anon`/`authenticated` have no grants.
- **Consequences:** isolation guaranteed by the database, even with a bug in the code. One isolation test per table becomes a gate. One more vendor (credential in Secret Manager). Risk of a pause for inactivity, mitigated by the 4x a day job. `SET LOCAL` requires all access to go through `db.user_session()`, and an architecture test forbids a raw connection outside `db/`.

### ADR-03: Data connector behind `DataProvider`; Meu Pluggy with a daily cadence
- **Context:** D5 (replaceable provider). Meu Pluggy updates once a day and the proxy item does not accept manual updates.
- **Decision:** the `DataProvider` interface uses neutral models. `PluggyProvider` is the only one to use HTTP with Pluggy and `FakeProvider` uses fixtures. The app has no "update now" (R3 revised).
- **Consequences:** changing providers = a new adapter + contract tests. Alerts arrive the day after the spending.

### ADR-04: Sync by Cloud Run Job + Scheduler, idempotent, in raw → normalized layers
- **Context:** the sync has to run without the PC on and without overwriting edits.
- **Options:** GitHub Actions cron; Cloud Run Job + Scheduler (JA-ADR-0016); endpoint called by cron.
- **Decision:** a Cloud Run Job `finapp-sync`, triggered 4x a day by Scheduler, without platform retry (the next run is the retry). It writes the raw JSON to `raw_records` and normalizes with an upsert by the provider's id. The user's edits live in their own columns (`*_source='user'`).
- **Consequences:** reprocessing = running again. A failing connection does not block the others. The image is the same as the web app's (CI deploys, Terraform ignores the image, as in JA-ADR-0016).

### ADR-05: Categorization = Pluggy category map + rules learned per merchant
- **Context:** the target is ≤ 10% manual correction (M1), with no LLM cost and with testable behavior.
- **Options:** own rules only; Pluggy map + rules; adding a free LLM as a fallback.
- **Decision:** priority manual > rule by `merchant_norm` > Pluggy map (user > global) > `Outros`. Each correction becomes a rule.
- **Consequences:** it is deterministic and free. The quality depends on the normalization. If M1 fails after 2 months, reconsider with an LLM (new ADR).

### ADR-06: Internal movements by matching amount and date
- **Decision:** the rules are described in "Business rules": bill by exact amount and due date window (or provider category); transfer with exact amount, accounts of the same user and up to 3 days, or provider category "Same person transfer*", even without the other account connected (owner's decision, 2026-12-23). An undo is final.
- **Consequences:** a bill payment with an amount different from the total (partial or revolving) depends on the provider category. If the bank gets it wrong and calls a payment to someone else "Same person", the spending disappears from the total until the user undoes it in "Revisar internas" (review internal movements). Unpaired cases appear in a "possible internal movement" filter for review.

### ADR-07: Competence month = month of the bill; future installments projected, not stored
- **Consequences:** the month's report matches the bill (M2); the spending screen uses the posting date and, for installments, one month each from the purchase on (R9, R13). The future installments are a projection and change if the purchase is reversed.

### ADR-08: Front end with Jinja2 + HTMX, no SPA
- **Context:** a single language, a single deploy, and roadmap-site's pattern.
- **Consequences:** a less rich UI than an SPA. Minimal JS, served locally, with a strict CSP.

### ADR-09: E-mail through Resend, without repeats
- **Decision:** a single sending module. `alert_log` with a unique key prevents repeats. The sender uses a verified domain or Resend's test domain in the pilot.
- **Consequences:** it is one more external account (key in Secret Manager). The limit of 100/day is more than enough.

### ADR-10: No keys and no secrets within the agents' reach
- **Decision:** WIF for CI (deploy/apply only from `main`, with the owner's approval in the `prod` environment), Secret Manager for values, and Terraform only creates secret containers. Development and tests use `FakeProvider` + local Postgres.
- **Consequences:** the factory can build and test everything without any secret. The bootstrap is done by the main session with the owner approving each command (the factory's exception FF2-7); the secret values are typed by the owner in their own terminal.

### ADR-11: Region `us-east1` (GCP) + `us-east-1` (Supabase)
- **Context:** the app and the database have to be close to each other, and the region's prices have to be the cheapest free-tier ones.
- **Consequences:** each request from Brazil takes ~120–150 ms longer, which is acceptable. The data stays in the USA, which is declared in the consent term (R21).

### ADR-12: Migrations in plain SQL, applied by a Cloud Run Job on deploy
- **Decision:** the files `db/migrations/NNNN_*.sql` are applied in order by `finapp migrate` (table `schema_migrations`). `deploy.yml` runs the `finapp-migrate` job before updating web and sync. In CI, the same command runs against the container's Postgres.
- **Consequences:** no migration ORM and a schema that is readable for review. A destructive migration requires a `strong` task and the owner's approval.

## Risks

| # | Risk | Mitigation | Owner |
|---|---|---|---|
| RK1 | Pluggy does not allow third parties to authorize their own Meu Pluggy in the owner's app (Q3) | Ask before E3. Plan B: E3 with OFX/CSV import for guests | Owner |
| RK2 | Pluggy's real format differs from the fixtures (installments, `billId`, amount signs) | The owner runs `finapp dump-shape --item <id>` locally, which exports **only the structure** (keys and types, without values) and feeds the fixtures | Owner + contract task |
| RK3 | Supabase's free tier changes or pauses the project | 4x a day job, weekly backup (`pg_dump` by the job to a GCS bucket) | Factory (task) |
| RK4 | An RLS bug exposes data between users | Forced RLS + a test per table as a gate + `strong` review of every migration | Factory + owner |
| RK5 | Guests without 2FA on their Google account | Ask for 2FA in the invitation. The owner is required to have it | Owner |
| RK6 | Internal movement detection fails (partial payment, Pix to oneself at another bank that is not connected) | Review filter + undo. Measure at the month closing (M2) | Factory |
| RK7 | IAP in test mode requires guests to consent again periodically | Acceptable for ≤ 10 users. Reconsider if it becomes a nuisance | Owner |
| RK8 | Unexpected cost on GCP | Budget with an alert at R$ 6 (about US$ 1), `max_instance_count=1` | Owner |
