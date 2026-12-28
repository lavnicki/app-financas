# Handoff — where we stopped

Updated on 2026-12-28. The next session (human or agent) reads this file first.

## State

- **App live** since 2026-12-23, for the owner only, with the first bank connected. Version in production: `0a098ab` (#306), deployed on 2026-12-27.
- **E1 (core):** merged, from A-T0 to A-T34c, except A-T35 and A-T36 (in progress) and A-T8 (`finapp dump-shape` is ready; it still has to be run with the real account). Also missing: A-T26 and validating the backup restore, the last pending item of A-T25.
- **Factory:** tag `v0.2.2` (`.fabrica/version`), level 2 with a delegated owner (`.fabrica/levels.md`).
- **Repositories** `app-financas` and `fabrica` public since 2026-12-18. Nothing real goes into code, issues, PRs or logs (#177).

## Next steps

| # | What | Who | Where |
|---|---|---|---|
| 1 | Check on screen the new categories ("Outros" keeps what has no user rule and no mapping, plus what was chosen by hand), the Parcelas tab and what is left after the card bill | Owner | A-T33, A-T34 |
| 2 | A-T8: the owner runs `finapp dump-shape --item <id>` on their own machine and exports only the structure of the real account, to check time zone, category list, installments and loan | Owner, then main session | A-T8, #96, #98, Q2 in `spec.md` |
| 3 | Validate the backup restore in a disposable Supabase project | Owner + main session | #258, `docs/backup.md` |
| 4 | A-T35: fix the competence month of a card purchase that has no bill yet, which affects `/relatorio`; before measuring M1 and M2 | Factory | #293 |
| 5 | A-T26: use the app for a full month and record M1, M2 and NF7, only as percentages and differences | Owner | `tasks.md` |
| 6 | A-T36: minor findings from the bootstrap and the screens | Factory | #282 |

E2 (budget, alerts, recurring, forecast) is only detailed after E1 is accepted.

## To confirm

- **Pluggy:** the trial period ends around 2027-01-07. It still has to be confirmed whether the Meu Pluggy connector stays free after that.
- **E3:** Pluggy's answer about third parties authorizing their own Meu Pluggy is still missing (Q3, RK1).

## Owner decisions that changed the spec on 2026-12-23

- The month, in Início and Gastos, is the one of the **purchase date**; only the report follows the competence month (R13, A-T32f).
- The highlight on Início is **how much is left after the next card bill**, not the net balance (R14, A-T34c).
- The Parcelas screen (R12) was brought forward from E2.
- "Same person transfer" counts as an internal movement, even without the other account connected (R8, A-T33).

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
