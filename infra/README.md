# infra

Terraform for finapp's Google Cloud side (ADR-01, ADR-04, ADR-10, ADR-11). Region `us-east1`.

A-T23 was split into three PRs to fit the 400-line limit (G4):

| Part | Files |
|---|---|
| A-T23a | `versions`, `variables`, `apis`, `state`, `registry`, `secrets`, `service_accounts`, `wif`, `terraform.tfvars.example`, this README, CI job `terraform` |
| A-T23b | `iam` (WIF → SAs, `tf-plan`/`tf-apply` roles, each SA with only its own secrets), `run` (`finapp-web` with IAP, jobs `finapp-sync` and `finapp-migrate`), `scheduler`, `outputs` |
| A-T23c | `monitoring`, `budget`, `scripts/plan_summary.py`, `.github/workflows/infra.yml` |

## What this root creates

- Project APIs (never turned off when they leave the list).
- State bucket (`prevent_destroy`, versioned, the live version and 10 more archived).
- Artifact Registry `finapp` (one image for the web app and the jobs).
- Secrets, **containers only**: `pluggy-client-id`, `pluggy-client-secret`, `db-url-app`,
  `db-url-sync`, `db-url-migrator`, `db-url-backup`, `resend-api-key`. The values are set
  by the owner, in their own terminal (`gcloud secrets versions add <id> --data-file=-`); agents never receive them.
- Service accounts: `finapp-web`, `finapp-sync`, `finapp-migrate`, `finapp-backup`,
  `scheduler-invoker`, `ci-deployer`, `tf-plan`, `tf-apply`.
- Workload Identity Federation for GitHub Actions, tied to the numeric ids of the repository and of the
  owner. Apply and deploy only from jobs in the `prod` environment, plan only in the `plan` environment (both with
  the owner's approval).
- IAM (`iam.tf`): `tf-plan` reads the state and only writes/deletes the `.tflock`; `ci-deployer` pushes the
  image, deploys and acts as the runtime SAs; role `finappSecretsAdmin` (secrets and their
  IAM, without reading values). The project roles of `tf-plan`/`tf-apply` come from the bootstrap (step 4).
  Each runtime SA reads only its own secrets (`secret_readers`): web `db-url-app` + Pluggy (Connect
  token); sync `db-url-sync` + Pluggy + `resend-api-key`; migrate only `db-url-migrator`.
- Cloud Run (`run.tf`): `finapp-web` with IAP directly on the service (no load balancer), `min=0`,
  `max=1` (on the service too, with a canary), `cpu_idle`; jobs `finapp-sync` and `finapp-migrate` without retry. All three with
  an explicit `FINAPP_ENV=prod` (#133) and the secrets as environment variables. The image and the traffic
  belong to CI (A-T24); Terraform ignores them. `iap_members` → `roles/iap.httpsResourceAccessor`; the
  `ci-deployer` also goes through IAP, only for the smoke test of `/health` and `/ready`.
- Scheduler (`scheduler.tf`): `finapp-sync` at 06h, 11h, 16h and 21h and `finapp-backup` on Sundays
  at 03h (`America/Sao_Paulo`).
- Backup (RK3, `backups.tf` + job `finapp-backup`): `finapp backup` runs `pg_dump --format=custom`
  (schema `public`) and writes `YYYY-MM-DD.dump` to the bucket `<project>-finapp-backups` (private; the
  `finapp-backup` SA only creates objects; dumps older than 57 days are deleted: 8 weekly ones remain, up to 9 for a day).
  The SA reads only `db-url-backup`. The job's image is updated by `deploy.yml` like the others.
  Without permission to overwrite (protection against tampering), a second manual run on the same
  day fails with 403: delete that day's dump first, with the owner's account. No Monitoring alert
  covers the backup (NF23: cost per condition); check the job's runs in the console.
- Monitoring (NF21): e-mail to the owner if `finapp-sync` fails or has no success within 26 h (a single
  condition: Monitoring charges per condition, check the prices, NF23). Budget: see below.

## Variables

See `terraform.tfvars.example`. The real `terraform.tfvars` is never tracked: locally it stays only on the
owner's machine; in CI the values come from GitHub variables and secrets (secrets as `TF_VAR_*`, only in the plan):

| Repository variable (not a secret) | Use |
|---|---|
| `GCP_WIF_PROVIDER` | output `workload_identity_provider`; while it does not exist, `plan` and `apply` are skipped |
| `TF_PLAN_SA`, `TF_APPLY_SA` | e-mails of the `tf-plan` and `tf-apply` SAs (output `service_accounts`) |

| Secret (in the `plan` and `prod` environments) | Use |
|---|---|
| `GCP_PROJECT_ID`, `TF_STATE_BUCKET` | `project_id`; `state_bucket_name` and the backend's bucket |
| `TF_IAP_MEMBERS` | `iap_members` in HCL/JSON, e.g. `["dono@exemplo.test"]` |
| `TF_ALERT_EMAIL` | `alert_email` |
| `TF_BILLING_ACCOUNT_ID` | `billing_account_id` (optional; empty = no budget through Terraform) |

## Bootstrap (A-T25, done by the owner)

1. Create the dedicated project and link billing.
2. On GitHub, create the `prod` environment with a required reviewer (the owner) and *deployment branches*
   restricted to `main`. The WIF provider also refuses `prod` tokens with a `ref` other than
   `refs/heads/main` (defense in depth, ADR-10). Also create the `plan` environment with a
   required reviewer: a PR's plan runs the PR's version with access to the state, only after approval.
3. First apply with local state and the owner's account: comment out the `backend "gcs"` block,
   `terraform init` and `terraform apply` only for the base (`-target` on `google_project_service.this`,
   `google_storage_bucket.tfstate`, `google_secret_manager_secret.this`,
   `google_service_account.this`, `google_project_iam_custom_role.secrets_admin` and
   `google_iam_workload_identity_pool_provider.github`). Create the IAP service agent:
   `gcloud beta services identity create --service=iap.googleapis.com`. Write the values of the
   secrets; only then the full `terraform apply` (Cloud Run refuses a secret without a version).
4. Project roles, only by the owner (`tf-apply` without `projectIamAdmin` cannot grant a project role,
   not even to itself): `gcloud projects add-iam-policy-binding <project> --member=serviceAccount:<sa> --role=…`
   - `tf-plan`: `roles/viewer`, `roles/iam.securityReviewer`.
   - `tf-apply`: `roles/iam.serviceAccountAdmin`, `roles/iam.serviceAccountUser`,
     `roles/iam.workloadIdentityPoolAdmin`, `roles/iam.roleViewer`, `roles/browser`,
     `roles/serviceusage.serviceUsageAdmin`, `roles/storage.admin`,
     `roles/artifactregistry.admin`, `roles/run.admin`, `roles/cloudscheduler.admin`,
     `roles/iap.admin`, `roles/monitoring.alertPolicyEditor`,
     `roles/monitoring.notificationChannelEditor` and `projects/$P/roles/finappSecretsAdmin`. No Owner, Editor or
     `roles/secretmanager.admin`. Changing the list or the custom role is a local task for the owner.
5. Restore the block and migrate the state to the bucket created:
   `terraform init -migrate-state -backend-config="bucket=<state-bucket>"`.
6. Create the secrets (`db-url-backup` only after the role in the section below) and, last, the variables (tables above): without `GCP_WIF_PROVIDER`, `plan` and
   `apply` in `infra.yml` are skipped; creating it turns the workflow on (plan on the PR, apply on `main`).

## Backup role (RK3, after the database bootstrap)

Only after A-T25 (`0000` creates `finapp_migrator` and the migrations create the tables: the
`alter default privileges ... for role finapp_migrator` and the `grant select` need them) and before
writing the value of `db-url-backup`. By the owner, on Supabase (`finapp_migrator` does not work: with forced
RLS the table owner also goes through the policies and the dump would come out with 0 rows). The password never
goes into the SQL editor (it stays in the history): create the role without a password and set it with `\password
finapp_backup` in `psql`, as for the other roles.

```sql
create role finapp_backup login bypassrls;
grant usage on schema public to finapp_backup;
grant select on all tables in schema public to finapp_backup;
grant select on all sequences in schema public to finapp_backup;
alter default privileges for role finapp_migrator in schema public grant select on tables to finapp_backup;
alter default privileges for role finapp_migrator in schema public grant select on sequences to finapp_backup;
```

The role only reads; the app's RLS does not change. The secret `db-url-backup` holds this role's URL through Supabase's **session
pooler** (the pooler's port 5432): the free plan's direct connection is IPv6 only and Cloud Run
goes out over IPv4; the transaction pooler (6543) does not work for `pg_dump`. To restore or check a
dump, follow `docs/backup.md` (migrate on an empty database and then only the data), in a disposable database,
never in the production one.

## Budget

R$ 6/month, about US$ 1 (the billing account is in BRL; the budget uses the account's currency), e-mail at 50/90/100% and at the 100% forecast. It lives in the billing account,
outside the roles of `tf-apply`. **Default:** `TF_BILLING_ACCOUNT_ID` empty and the owner creates it once with
the command below. **Through Terraform:** `roles/billing.costsManager` (`tf-apply`) and `roles/billing.viewer` (`tf-plan`) on the account.

`<project>` is the id of the project that pays for the API call; the filter takes the project's number
(`gcloud projects describe <project> --format='value(projectNumber)'`), as in `budget.tf`.

```
gcloud billing budgets create --billing-project=<project> \
  --billing-account=<billing-account-id> --display-name=finapp --budget-amount=6BRL \
  --filter-projects=projects/<project-number> \
  --threshold-rule=percent=0.5 --threshold-rule=percent=0.9 --threshold-rule=percent=1.0 \
  --threshold-rule=percent=1.0,basis=forecasted-spend
```

## Local check (no credentials)

```
docker run --rm -v "$PWD/infra:/w" -w /w hashicorp/terraform:1.9.8 fmt -check -recursive
docker run --rm -v "$PWD/infra:/w" -w /w --entrypoint sh hashicorp/terraform:1.9.8 \
  -c "terraform init -backend=false -input=false >/dev/null && terraform validate"
```

CI runs the same in the `terraform` job.
