<!-- fabrica: v0.2.2 -->
# Autonomy level of this product

Current level: 2

## History

| Date | From | To | Reason |
|---|---|---|---|
| 2026-12-14 | 0 | 1 | The owner started launching Codex as the reviewer (PRs #5 and #6) |
| 2026-12-15 | 1 | 1 | Delegated owner (FR12) turned on by the owner's decision ("I want you to do everything, using the software factory, I don't want to keep approving things", translated from Portuguese); policy in `.fabrica/policy.toml` (G1 = `quality`, `db`; G2 = `sensitive`; G3 = `review`; G4 = `size`) |
| 2026-12-16 | 1 | 2 | Owner's decision, with 25 agreements in a row (criterion: 10). The delegated owner (FR12) stays on: merging still goes through `fabrica merge-check`, which on level 2 requires the `level-2` label on the PR. No GitHub auto-merge (private repository on the Free plan, FQ7) |

## Agreements in a row

Agreements in a row: 101

Counted up to 2026-12-14: #5, #6, #8, #9, #16, #13, #20, #14 and #15. No reviewer finding was refused; #13 reached the 4th cycle (`needs-human`) and the owner delegated the fix to the main session, without disagreeing with the reviewer.

Counted up to 2026-12-15: #21 (split of A-T3).

Counted on 2026-12-16, all by delegated merge (FR12) after the coordinator followed the reviewer (#53 was merged on 2026-12-15 and entered the count on 2026-12-16): #53, #34, #55, #35, #58, #36, #37, #62, #64, #38, #67, #39, #70, #40 and #73. No finding was refused. Minors and #36's major became follow-up issues (#54, #59, #60, #61, #65, #66, #68, #69, #72, #74). The 4th cycles (#35, #38) and the re-specification of #64 were delegated decisions recorded in the PRs.

Counted on 2026-12-24, all at once, from the PR records. The counter went back to zero at #94 (2026-12-16): the coordinator refused the cycle 1 blocker, which counted the fixtures in G4, and recorded the disagreement with the reviewer. After it, up to #303, there are 101 PRs merged with the comment "Decisão delegada: merge" ("Delegated decision: merge") and a last report of `REVIEW: APPROVED`. #100 and #126 were left out, re-specified in #103 and #127 after the 3rd cycle; GitHub shows them as merged because the new PRs started from their branches. A finding postponed to a follow-up without disputing its merit (like a blocker from #215, which went to #113) did not count as a disagreement. The comments mark the audit batches, but no result of an audit by the owner was recorded.

Counts the consecutive PRs in which the owner agreed with the reviewer. Goes back to zero at each disagreement. On reaching 10, the owner may decide to move up to level 2. A production regression coming from a self-approved PR moves down one level, with a line in the history.

`.fabrica/policy.toml` is the part the machine reads: level, delegated owner (the factory's FR12) and the checks that prove G1–G4. It changes together with this file, by the owner's decision. With `delegated_owner = true`, a PR merged by delegation in which the coordinator followed the reviewer adds 1 to `Agreements in a row`; if the owner disagrees in the audit (1 in 5 PRs), the counter goes back to 0 and the delegation is turned off.
