# Personal finance app — Spec

> SDD Phase 2 (Requirements). Technology-agnostic document: it describes **what** and **why**.
> Origin: brainstorm of 2026-12-13 (phases 0 and 1), decisions D1–D8.
> The software factory's requirements live in the `fabrica` repository (`specs/fabrica/spec.md`).

## Problem

Today there is no control over personal finances: only the card bill and the statement are looked at. Three things are missing:

1. **Where the money goes**: categorized spending.
2. **Planning and budget**: monthly targets, installments and future commitments.
3. **Consolidated view**: accounts, cards and loan in a single place.

## Goal and success metric

**Goal**: a responsive web app (PC and phone) that solves the three pains with **automatic** data entry, first for the project owner and then for a small group (fiancée and a few more users).

**Pilot success metrics** (app side):

- **M1**: close **1 real month** in the app. The imported month shows spending by category, and **≤ 10% of the transactions** need a manual category correction.
- **M2**: the month's spending in the app, by competence month (the report's total, which may differ from the one on the Gastos screen), **matches the sum of card bill + account debits**, without double counting bill payments or internal transfers (tolerated difference: R$ 0.00 after reconciliation).
- **M3**: **cost ≈ zero** beyond the subscriptions that already exist: free tiers only, with a budget alert at R$ 6/month (about US$ 1) in the cloud.

> The metric "≥ 70% of the tasks became a PR made by an agent" belongs to the factory and is in the `fabrica` repository (`specs/fabrica/spec.md`).

## Deliveries (build order)

| Stage | Contents | Users | Requirements |
|---|---|---|---|
| **E1 — Core** | Connection and sync, transactions, categorization with learning, internal movements, installments, consolidated view | Owner only | R1–R9, R12–R14, R22 |
| **E2 — Planning** | Budget by category, e-mail alerts, views of the future | Owner only | R10, R11, R15–R17 |
| **E3 — Users** | User accounts for the fiancée and others (5–10), "household" group, privacy/LGPD | 5–10 | R18–R21 |

**Status on 2026-12-24:** E1 is live, with R12 brought forward from E2; measuring M1 and M2 over a full month is still missing (A-T26).

The M1 criterion depends only on **E1**. E2 and E3 are part of the MVP, but only start after M1 is reached.

## Out of scope (pilot)

- **Investments** (CDB, funds, Tesouro etc.): left for after the MVP.
- Selling the app, paid plans, billing and open public sign-up.
- More than 10 users and paid Open Finance providers.
- Manual OFX/CSV import as the main flow (it may exist as a contingency, it is not a requirement).
- Native store app (iOS/Android). The app is responsive web (D4).
- Push notifications and messaging (Telegram etc.). The alert channel is e-mail.
- Payments or any action that **moves** money: the app is read-only.

## Personas and stakeholders

| Persona | Description |
|---|---|
| **Owner** | Main user and owner of the project. Defines what to build, approves specs and keeps the production secrets |
| **Partner (fiancée)** | User with their own data. Shares part of the accounts/budgets with the owner in a "household" group |
| **Guest** | Up to ~8 other people invited by the owner, each with fully isolated data |
| **Factory (bots/agents)** | Builds and maintains the app. **Never** accesses real financial data or secrets (D6) |

## Glossary

- **Connection**: the user's link with a financial institution through the data provider (Meu Pluggy, behind a replaceable connector, D5).
- **Internal movement**: money that only changes place between accounts of the same user (bill payment, transfer between own accounts). It is neither spending nor income.
- **Competence month of an installment**: the month of the card bill in which the installment is charged.
- **Net balance**: balance of the checking accounts − open card bills − outstanding balance of financing/loans.
- **"Household" group**: two users who choose to share specific accounts and budgets.

## Functional requirements

### Connection and sync (E1)

**R1 — Connect accounts**
As the owner, I want to connect my checking account, my credit cards and my financing/loan so that transactions come in by themselves.
- **Given** that I have an account at the data provider with linked institutions, **when** I enter my provider credential in the app, **then** the app lists the available connections and imports the accounts of the types *checking account*, *credit card* and *financing/loan*.
- **Given** that a connection brings an investment account, **when** it is imported, **then** the app ignores it in the pilot, without breaking the import.
- **Given** that I entered an invalid credential, **when** the app tries to use it, **then** it shows a clear error and does not store the credential.

**R2 — Import initial history**
As the owner, I want the first sync to bring the **last 12 months** so I can compare months and see seasonal spending.
- **Given** a newly connected account, **when** the first sync happens, **then** the app imports the transactions of the last 12 months, or the most the provider makes available, if less.
- **Given** that the provider delivered less than 12 months, **when** I view the account, **then** the app shows from which date there is data.

**R3 — Automatic sync**
As the owner, I want the data to update by itself every day so that alerts and balances stay close to reality.
- **Given** active connections, **when** the provider publishes the daily data update (Meu Pluggy: once a day), **then** the app takes it in within ~6 hours, with no action from me.
- There is no "update now" button: the provider does not accept manual updates of Meu Pluggy connections (revised in Phase 3).
- **Given** any account, **when** I view it, **then** the app shows the date/time of the last successful sync.

**R4 — No duplicates**
As the owner, I want the same transaction never to appear twice, even when syncing several times a day.
- **Given** a transaction already imported, **when** it comes again in a sync, **then** the app updates the existing record (e.g. pending → posted, adjusted amount) and does not create another.
- **Given** that the provider removes or reverses a transaction, **when** I sync, **then** the app reflects the reversal without leaving the original spending counted twice.

**R5 — Sync failure**
As the owner, I want to know when a connection has stopped updating so I do not decide with old data.
- **Given** that a connection's sync failed (e.g. expired consent), **when** I open the app, **then** I see "data out of date since <date>" on the affected account and a way to reconnect.
- **Given** the same failure, **when** it persists after the automatic retries, **then** I receive **one** e-mail saying which connection needs action (without repeating the e-mail on every attempt).

### Transactions and categorization (E1)

**R6 — Default and editable categories**
As the owner, I want to start with a ready-made list of categories and be able to adjust it to my way.
- **Given** a new user, **when** they enter for the first time, **then** there is a default list of categories (in the app: Mercado, Restaurante, Transporte, Moradia, Saúde, Lazer, Assinaturas, Educação, Pix e transferências, Boletos, Financiamentos, Serviços, Outros).
- **Given** that the app gains a new default category, **when** the next sync runs, **then** it appears for those who already use the app, and the already imported transactions that the app had put in Outros and that the bank classifies in it move to it, in any month. What I corrected by hand does not change. The same applies to a category of the bank that the app starts to recognize.
- **Given** the list of categories, **when** I create, rename or delete a category, **then** the change applies to all my screens and reports.
- **Given** that I merge category A into category B, **when** I confirm, **then** all of A's transactions and rules move to B.

**R7 — Automatic categorization with learning**
As the owner, I want transactions to arrive already categorized and the app to learn from my corrections.
- **Given** a new transaction, **when** it is imported, **then** the app assigns a category automatically and marks whether it was automatic or set by me.
- **Given** that I correct a transaction's category (e.g. "PAG*JOAO" from Outros to Restaurante), **when** I save, **then** that transaction changes **and** future similar transactions start receiving the new category.
- **Given** that I corrected a transaction's category manually, **when** new syncs happen, **then** the app never overwrites that choice.
- **Given** a closed month, **when** I measure the corrections, **then** the fraction of manually corrected transactions is visible (to measure M1).

**R8 — Internal movements**
As the owner, I want bill payments and transfers between my accounts not to count as spending, so the same money is not counted twice.
- **Given** a debit in the checking account that corresponds to the payment of a bill of one of my cards, **when** it is imported, **then** the app marks it as an *internal movement* and takes it out of the spending and income totals.
- **Given** an outflow in one of my accounts and an inflow of the same amount in another of my accounts on close dates, **when** both are imported, **then** the app marks them as an internal transfer.
- **Given** a checking account transaction that the bank classifies as a transfer to myself, **when** it is imported, **then** the app marks it as an internal transfer, even if the other account is not connected (owner's decision, 2026-12-23). This also applies to those already imported, in any month, and even if I corrected the category: the corrected category stays, but the transaction leaves the totals until I undo the mark.
- **Given** a wrong automatic mark, **when** I undo it, **then** the transaction counts as spending/income again and the app does not mark it again in later syncs.

**R9 — Installment purchases, installment by installment**
As the owner, I want installment purchases to count as spending installment by installment, not the full amount in the month of the purchase. On the screens, the installments count one per month from the purchase on: the 1st in the month of the purchase, the 2nd in the next one, whatever date the bank gives each of them (owner's decision, 2026-12-28); in the report, in the month of the card bill.
- **Given** a purchase of R$ 1,200 in 12 installments, **when** I view the spending, **then** each of the 12 months from the purchase on shows R$ 100 in that category (in the report, by the month of the bill in which it is charged).
- **Given** an installment, **when** I view it, **then** the app shows "n of N" and the description of the original purchase.
- **Given** that I categorize an installment, **when** I save, **then** the same category applies to the other installments of the same purchase.

### Spending and consolidated view (E1)

**R13 — Spending by category**
As the owner, I want to see how much I spent per category in each month to understand where the money goes.
- **Given** a month, **when** I open the spending screen, **then** I see the total spent, the breakdown by category and the list of transactions in each category, already without internal movements (R8) and with installments handled as in R9. The month is that of the **posting date**, in checking account and card (owner's decision, 2026-12-23); an installment counts as in R9, one per month from the purchase on (owner's decision, 2026-12-28).
- **Given** two months, **when** I compare them, **then** I see the variation by category.
- **Given** the closed month, **when** I compare, in the month's report, the app's total by competence month with card bill + account debits, **then** the amounts match (M2).

**R14 — Consolidated view**
As the owner, I want a number that says "how much I really have" and the detail per account.
- **Given** my synced accounts, **when** I open the main screen, **then** I see each checking account, card and loan with its amount and the date of the last update.
- **Given** that I owe on the card, **when** I open the main screen, **then** the highlight is **how much is left after the next card bill** (accounts − next bill of each card); what remains for the following bills, the loans and the **net balance** (accounts − all card debt − outstanding loan balance) appear below it, separately (owner's decision, 2026-12-23). When the amount of the next bill has not come from the bank yet, it is estimated and the screen says so.
- **Given** that I owe nothing on cards, **when** I open the main screen, **then** the highlight is how much I have in the accounts, and the net balance only appears separately if there is a loan.
- **Given** an out-of-date account (R5), **when** I view the net balance, **then** there is a warning that it includes out-of-date data.

> Note: R14 is part of E1 (core), despite its number.

### Planning (E2)

**R10 — Budget by category**
As the owner, I want to set a monthly cap per category and see how much is left.
- **Given** that I set Mercado = R$ 1,500 for the month, **when** I open the budget, **then** I see spent, remaining and % used for each category with a cap.
- **Given** the previous month's budget, **when** a new month starts, **then** the caps are copied as a starting point, and I can edit them.
- **Given** a category without a cap, **when** I view the budget, **then** its spending appears in a "no budget" block.

**R11 — Budget alerts by e-mail**
As the owner, I want to be told by e-mail when a category gets close to its cap or goes over it.
- **Given** a category with a cap, **when** the spending reaches **80%** and then **100%** of the cap, **then** I receive one e-mail per threshold per category per month (no repeats).
- **Given** that I do not want alerts for a category, **when** I turn them off, **then** I do not receive e-mails about it.

**R12 — Future card installments**
As the owner, I want to know how much is already committed in the next card bills.
- **Given** installment purchases in progress, **when** I open "Parcelas", **then** I see, for each of the next months, the total of installments already committed per card.
- **Given** the same purchases, **when** I open "Parcelas", **then** I see, per purchase, the store, which installment it is on (3 of 10), the installment amount, how much is left to pay and the month it ends.

> Note: R12 was brought forward to before E2 (owner's decision, 2026-12-23): without it, the net balance looked like a debt of this month alone.

**R15 — Loan**
As the owner, I want to follow my financing/loan.
- **Given** a connected loan, **when** I open it, **then** I see the outstanding balance, the installment amount, the installments paid and remaining and the expected end date (as far as the provider supplies it; what is missing appears as "not informed" and can be filled in by hand).

**R16 — Recurring spending**
As the owner, I want to see the subscriptions and fixed bills expected for the month.
- **Given** the history, **when** a transaction repeats with a similar merchant and amount in consecutive months, **then** the app suggests it as recurring.
- **Given** a suggestion, **when** I confirm or reject it, **then** the app starts considering it (or not) in the forecasts.

**R17 — Balance forecast for the month**
As the owner, I want to estimate how my checking account ends the month.
- **Given** the current balance, the confirmed recurring items (R16), the bill due and the loan installments, **when** I open the forecast, **then** I see the estimated balance at the end of the month and which items make up the estimate.

### Users and sharing (E3)

**R18 — User accounts**
As the owner, I want to invite up to ~10 people (starting with my fiancée) to use the app with their own data.
- **Given** that I am the owner, **when** I invite someone, **then** the person creates their own access with a second factor (R22). There is no public sign-up.
- **Given** a user, **when** they connect their banks, **then** they use their **own** account at the data provider and their own credential (each person with their own connection limit).

**R19 — Isolation**
As a user, I want nobody (not even the owner) to see my data unless I share it.
- **Given** two users without a group, **when** either of them browses the app or calls any feature, **then** they never see the other's data.
- **Given** the project owner, **when** they use the app, **then** there is no "administrator" screen that exposes other users' transactions.

**R20 — "Household" group**
As the owner and as the partner, we want to share some accounts and budgets to see the couple's financial life.
- **Given** two users, **when** one invites the other to a group and the other accepts, **then** a group of 2 people is formed.
- **Given** a group, **when** each person chooses which accounts and which budgets to share, **then** the other sees **only** what was shared, added up in a "household" view.
- **Given** that someone leaves the group or stops sharing something, **when** they confirm, **then** the other loses access immediately.

**R21 — Privacy and LGPD**
As a user, I want to know what is stored and be able to delete everything.
- **Given** an invitation, **when** the user creates their access, **then** they accept a simple term saying which data is collected, what for and where it is stored.
- **Given** a user, **when** they ask to delete the account, **then** all their data and credentials are permanently deleted, and they receive a confirmation.
- **Given** a user, **when** they ask, **then** they can export their own transactions.

## Non-functional requirements

### Data source
- **NF1**: the source is Meu Pluggy, accessed **only** through a connector with the app's own interface (D5). Changing providers must not require changes outside the connector.
- **NF2**: read-only. The app never starts payments or moves money.
- **NF3**: respect the provider's limits and terms. The sync frequency (R3) adjusts to what the provider allows.

### Volume
- **NF4**: order of magnitude: up to 10 users × up to 5 connections × ~300–500 transactions/month per user. Less than 100 thousand transactions in 1 year. Volume is not a risk factor.

### Frequency and latency
- **NF5**: the provider updates once a day. The app queries the provider a few times a day and takes in the update within ~6 h. No manual sync.
- **NF6**: a new transaction must be categorized and reflected in spending, budget and alerts **in the same sync run** in which it arrived.
- **NF7**: main screens load in ≤ 2 s on an ordinary 4G connection.

### Data quality
- **NF8 (uniqueness)**: zero duplicate transactions (R4). Each transaction has a stable identifier from the provider.
- **NF9 (consistency)**: internal movements never enter spending/income (R8). Once all the installments of a purchase are posted, their sum equals the purchase's total amount. While some are missing, only the posted amounts are exact: the projection of the rest (R12) may differ by cents.
- **NF10 (reconciliation)**: for each closed card bill, the sum of the postings in the app equals the bill total reported by the provider; a divergence raises a warning.
- **NF11 (completeness)**: every transaction has account, date, amount, description and category (even if it is "Outros").
- **NF12 (traceability)**: the app keeps the original data received from the provider, separate from the user's corrections, so it can reprocess without losing edits.

### History and retention
- **NF13**: initial history of 12 months (R2). The data is kept for as long as the user keeps the account. Permanent deletion on request (R21).

### Security and privacy
- **NF14 / R22**: access only for invited accounts, with Google login and the Google account's second factor (required from the owner; recommended to guests). The app does not store passwords. Sessions expire.
- **NF15**: provider credentials and sensitive data are stored **encrypted**. Credentials never appear in logs, screens or error messages.
- **NF16**: data hosted in the cloud (free tier), accessible without the owner's PC being on. Isolation between users guaranteed in the database.
- **NF17**: isolation between users guaranteed at the data level, not only on the screens (R19).
- **NF18**: the factory (bots/agents) **never** reads real financial data or secrets. Development and tests use only fictitious data (D6).
- **NF19**: minimum LGPD for 5–10 invited users: consent term, export and deletion (R21).

### Notifications
- **NF20**: single channel = e-mail (budget and connection failure alerts). No repeats for the same event.

### Availability
- **NF21**: no formal SLA. Sync failures must be visible (R5), never silent.

### Platform
- **NF22**: responsive web, usable on phone and desktop (D4).

### Cost
- **NF23**: monthly infrastructure cost ≈ **R$ 0** (free tiers), with a budget alert at R$ 6/month (about US$ 1). If any requirement calls for spending, it goes back to the owner for a decision before being built.

## Traceability of the pains

| Pain | Requirements |
|---|---|
| 1. Where the money goes | R1–R9, R13 |
| 2. Planning and budget | R10–R12, R15–R17 |
| 3. Consolidated view | R14, R15, R20 |
| Cross-cutting (users, security) | R18–R22, NF1–NF23 |

## Assumptions

- P1: Meu Pluggy supplies transactions, balances, bills and installments from the owner's banks/cards, with a stable identifier per transaction.
- P2: Meu Pluggy supplies financing/loan data (outstanding balance and installments). If it does not, R15 accepts manual entry.
- P3: each invited user agrees to create their own Meu Pluggy account.
- P4: there are enough free tiers to host the app, database, scheduled sync and e-mail for ≤ 10 users.
- P5: Meu Pluggy's terms allow the app to use other people's credentials, supplied by them, for personal use.

## Open questions

| # | Question | Owner / next step |
|---|---|---|
| Q1 | ~~Does Meu Pluggy allow syncing every 4–6 h?~~ **Answered**: no. It updates once a day and the proxy connection does not accept manual updates. R3/NF5 revised | Closed |
| Q2 | Does Meu Pluggy bring financing/loan data from your banks (P2)? The docs list *Loan* as a product; it still has to be confirmed with your banks, and so do installments and the length of the history | Owner: test with the real account (not through the bots) |
| Q3 | Can other people authorize their own Meu Pluggy in the owner's developer app (P5)? The docs do not answer | Owner: ask on Pluggy's Discord/support before E3 |
| Q4 | ~~Categorization strategy~~ **Answered**: mapped Pluggy category + rules learned per normalized merchant (design, ADR-05) | Closed |
| Q5 | ~~Stack~~ **Answered**: Python/FastAPI on Cloud Run + IAP, Supabase Postgres with RLS, Resend (design, ADR-01..04, ADR-09) | Closed |
| Q6 | ~~Final list of default categories (R6)~~ **Answered**: `config/default_categories.yaml`, with the four categories added in A-T33 (2026-12-23) | Closed |
| Q7 | ~~Internal transfer criterion~~ **Answered**: exact amount, up to 3 days (design, ADR-06) | Closed |
| Q8 | Investments: when they come in and whether Meu Pluggy covers them | Post-MVP |
| Q9 | Business model if it is ever sold (Open Finance cost per user, full LGPD) | Outside the pilot |

## Decisions made in Phase 2

| # | Decision |
|---|---|
| F2-1 | The pilot covers checking account, credit card and financing/loan. Investments are out |
| F2-2 | Categories: default list + editable (create, rename, merge) |
| F2-3 | A category correction learns and applies to future similar transactions, and never overwrites a manual choice |
| F2-4 | Bill payments and transfers between own accounts are detected and excluded from spending, with undo |
| F2-5 | ~~Installments count in the month of the bill (cash basis)~~ → revised on 2026-12-23: on the screens, they count on the posting date; in the report, in the month of the bill → revised on 2026-12-28: on the screens, one per month from the purchase on (R9, R13) |
| F2-6 | Initial history: 12 months (or the maximum available) |
| F2-7 | Budget by monthly cap per category |
| F2-8 | Views of the future: card installments, loan, recurring items and balance forecast |
| F2-9 | E-mail alerts at 80% and 100% of the cap, plus a connection failure notice |
| F2-10 | ~~Main screen: net balance + detail per account~~ → revised on 2026-12-23: the highlight is how much is left after the next card bill; the net balance goes below (R14) |
| F2-11 | ~~Sync every 4–6 h~~ → revised in Phase 3: once a day (Meu Pluggy's limit), without an update button |
| F2-12 | Access with Google login + 2nd factor (through IAP). Data in a free-tier cloud, with encryption and isolation in the database |
| F2-13 | 5–10 invited users, individual data + optional "household" group with selective sharing |
| F2-14 | Each user uses their own Meu Pluggy account |
| F2-15 | Order: E1 core (owner) → E2 planning → E3 users |
| F2-16 | The factory's requirements in a separate spec, in the `fabrica` repository |
