# Handoff — where we stopped

Updated on 2026-12-28. The next session (human or agent) reads this file first.

## State

- **App live** since 2026-12-23, for the owner only, with the first bank connected. Version in production: `6b923a7` (#317), deployed on 2026-12-28.
- **E1 (core):** merged, from A-T0 to A-T39, except A-T8 (the owner ran `finapp dump-shape` on 2026-12-28; its answers still have to go into the spec). Also missing: A-T26 and validating the backup restore, the last pending item of A-T25.
- **Factory:** tag `v0.2.3` (`.fabrica/version`), level 2 with a delegated owner (`.fabrica/levels.md`).
- **Repositories** `app-financas` and `fabrica` public since 2026-12-18. Nothing real goes into code, issues, PRs or logs (#177).

## Next steps

| # | What | Who | Where |
|---|---|---|---|
| 1 | Check on screen the new categories ("Outros" keeps what has no user rule and no mapping, plus what was chosen by hand), the Parcelas tab and what is left after the card bill | Owner | A-T33, A-T34 |
| 2 | A-T8: `finapp dump-shape` was run on 2026-12-28; write its answers in the spec and the fixtures (every instant has a time zone, bills have a closing date, 12 months of history), check the category list and the financing classification | Main session | A-T8, #96, #98, Q2 in `spec.md` |
| 3 | Validate the backup restore in a disposable Supabase project | Owner + main session | #258, `docs/backup.md` |
| 4 | After a sync with new data, check Parcelas (one line per purchase), Gastos (one installment per month) and that a corrected category reaches the whole purchase (A-T37 to A-T39); in `/relatorio`, a purchase without a bill now counts in the month of the bill expected to charge it, so one already in the open bill, due next month, is no longer in the current month (A-T35) | Owner | App |
| 5 | A-T26: use the app for a full month and record M1, M2 and NF7, only as percentages and differences | Owner | `tasks.md` |

E2 (budget, alerts, recurring, forecast) is only detailed after E1 is accepted.

## To confirm

- **Pluggy:** the trial ends around 2027-01-07. Per Pluggy's pricing page (read on 2026-12-28), connections with real accounts then pause, and reading one's own data stays free through **Pluggy Passport**, with credentials of its own and `itemId`s copied by hand. Still to confirm whether the app's current MeuPluggy connections keep working; otherwise, switch the credentials and register the new `itemId`s without duplicating the history.
- **E3:** Pluggy's answer about third parties authorizing their own Meu Pluggy is still missing (Q3, RK1).

## Owner decisions that changed the spec

- On 2026-12-28: in Início and Gastos, installments count **one per month from the purchase on**, whatever date the bank gives them (R9, A-T38).
- On 2026-12-23: the month, in Início and Gastos, is the one of the **purchase date**; only the report follows the competence month (R13, A-T32f).
- On 2026-12-23: the highlight on Início is **how much is left after the next card bill**, not the net balance (R14, A-T34c).
- On 2026-12-23: the Parcelas screen (R12) was brought forward from E2.
- On 2026-12-23: "Same person transfer" counts as an internal movement, even without the other account connected (R8, A-T33).

## Preparing a new machine

1. `gh auth login` and clone `fabrica` and `app-financas` side by side. `fabrica` stays at the tag in `.fabrica/version`.
2. In each repository, use the GitHub noreply e-mail in `git config user.email` (GitHub refuses a push with the private e-mail).
3. Create each venv with `pip install -e ".[dev]"`; in `fabrica`, also `pre-commit install`.
4. Orca: register this repository and mark it as trusted in Codex ("Before anything else" in `runbook-orca.md`). Codex must not open in "YOLO mode" (step C2).
5. Database tests: Docker. `psql` and Terraform can run in a container (`postgres:17`, `hashicorp/terraform:1.9.8`).

## How the reviewer works

- It runs in a new session, with a model different from the builder's, and writes the report to `.review/pr-<n>.md` (outside git).
- Whoever launched it publishes the report with `gh pr review <n> --comment --body-file .review/pr-<n>.md`, **before** pushing the next cycle's commit: a `CHANGES_REQUESTED` published on the new commit fails its `review` check and blocks `merge-check`.
- G3 only accepts a report made on the PR's current commit.
- Parallel PRs that touch the same directory: update with `main` and review again before merging. On 2026-12-18, #199 and #200 each passed on an old base and together broke `main`.
