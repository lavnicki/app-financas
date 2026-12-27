# Bootstrap (A-T25)

The single bootstrap script, in the order in which the steps depend on each other. It brings together
`infra/README.md` (Terraform), `docs/deploy.md` (A-T24) and `docs/backup.md` (A-T27). This
file **holds no values**: project ids, e-mails, passwords, URLs and keys stay only on the owner's machine
and terminal, in Secret Manager and in GitHub secrets. Tick each step when it is done.

**Status on 2026-12-24:** environment created and app live since 2026-12-23. From 9.4, the dump was generated;
validating the restore is still missing (#258). To recreate the environment from scratch, follow the whole list again.

Passwords and keys are generated and typed **by the owner**, never by an agent (NF18). They never go
into Supabase's SQL Editor (which keeps the history), the chat or tracked files.

Prerequisites on the owner's machine: `gcloud` logged in with the owner's account, Terraform 1.9.8 (or
`docker run hashicorp/terraform:1.9.8`), `psql` 17 and the project's venv (`pip install -e .`).

## 1. Google Cloud

- [x] 1.1 Create the dedicated project and link billing (`gcloud projects create`,
      `gcloud billing projects link`).
- [x] 1.2 Budget of R$ 6 (about US$ 1, in the account's currency): by default, `gcloud billing budgets create` with 50/90/100% and the
      100% forecast (`infra/README.md`, "Budget").
- [x] 1.3 IAP OAuth client by hand in Google Auth Platform: External audience, test mode,
      *test users* = the owner (guests come later). Keep the client id for step 6.

## 2. GitHub: environments

- [x] 2.1 `prod` environment: required reviewer (the owner) and *deployment branches* only `main`.
- [x] 2.2 `plan` environment: required reviewer (the owner). A PR's plan runs the PR's version
      with access to the state; it only runs after your approval.

## 3. Terraform: base with local state

Follow `infra/README.md`, "Bootstrap", steps 3 to 5:

- [x] 3.1 Local `terraform.tfvars` (from `terraform.tfvars.example`; never tracked).
- [x] 3.2 Comment out `backend "gcs"`, `terraform init` and `terraform apply` only for the base (the `-target`s
      listed in the README).
- [x] 3.3 IAP service agent: `gcloud beta services identity create --service=iap.googleapis.com`.
- [x] 3.4 Project roles for `tf-plan` and `tf-apply`, by the owner (list in the README, step 4).
- [x] 3.5 Restore `backend "gcs"` and `terraform init -migrate-state -backend-config="bucket=..."`.

## 4. Supabase and database

- [x] 4.1 Project in the `us-east-1` region. **Turn off the Data API.** Note the Postgres major version:
      if it is not 17, adjust `PG_MAJOR` (`docs/backup.md`, "pg_dump version").
- [x] 4.2 Check that the `main` SHA to use has the `quality` and `db` CI jobs green.
- [x] 4.3 In your own terminal, with the administrator's (`postgres`) URL through the **session pooler**
      (the pooler's port 5432; the free plan's direct connection is IPv6 only) in `FINAPP_DB_URL` and the password
      chosen for the app in `FINAPP_APP_DB_PASSWORD`: `finapp migrate`. This creates the roles
      (`finapp_app`, `finapp_migrator`, `finapp_sync`), the tables and the RLS.
- [x] 4.4 Passwords for `finapp_migrator` and `finapp_sync` with `\password <role>` in `psql`.
- [x] 4.5 Backup role: the SQL in `infra/README.md`, "Backup role", and `\password finapp_backup`.
- [x] 4.6 Build the URLs through the pooler: `db-url-app`, `db-url-sync` and `db-url-migrator` in
      transaction mode (6543); `db-url-backup` on the session pooler (5432). Validate the connection with
      `db-url-migrator` before the 1st deploy.

## 5. Pluggy and Resend

- [x] 5.1 Pluggy: account, Development Application and MeuPluggy connector. The owner connects their own
      banks at meu.pluggy.ai (the app only reads through Pluggy).
- [x] 5.2 Resend: account and API key (test domain in the pilot).

## 6. Secret values

- [x] 6.1 In your own terminal, one at a time: `gcloud secrets versions add <name> --data-file=-`
      for `pluggy-client-id`, `pluggy-client-secret`, `db-url-app`, `db-url-sync`,
      `db-url-migrator`, `db-url-backup` and `resend-api-key`.
- [x] 6.2 Full `terraform apply`, still local (Cloud Run refuses a secret without a version).

- [x] 6.3 Attach the OAuth client (1.3) to the IAP of `finapp-web`. Without it the app answers 502 "Empty Google
      Account OAuth client ID(s)/secret(s)". The client needs the redirect URI
      `https://iap.googleapis.com/v1/oauth/clientIds/<client id>:handleRedirect`. The owner sends
      `accessSettings.oauthSettings` (`clientId`, `clientSecret`) with `gcloud iap settings set
      <file> --project=<project> --resource-type=cloud-run --region=us-east1
      --service=finapp-web` and deletes the file. Check: opening the URL redirects to the Google login.

## 7. GitHub: variables and secrets

Create this one last: the variable `GCP_WIF_PROVIDER` turns on `infra.yml` and `deploy.yml`.

- [x] 7.1 Secrets in the `plan` and `prod` environments: `GCP_PROJECT_ID`, `TF_STATE_BUCKET`,
      `TF_IAP_MEMBERS` and `TF_ALERT_EMAIL`. `TF_BILLING_ACCOUNT_ID` only if the budget is created by
      Terraform: by default, do not create it (GitHub does not accept an empty secret; missing already counts as empty).
- [x] 7.2 Secret `IAP_CLIENT_ID` in the `prod` environment (the client from step 1.3).
- [x] 7.3 Repository variables: `TF_PLAN_SA`, `TF_APPLY_SA`, `CI_DEPLOYER_SA` (`service_accounts`
      outputs) and, finally, `GCP_WIF_PROVIDER` (output `workload_identity_provider`).
- [x] 7.4 Run `infra` through `workflow_dispatch` on `main` and approve it in `prod`: the apply from
      GitHub should finish with no changes (it confirms the WIF and the `tf-apply` roles).

## 8. First deploy and the owner as a user

- [x] 8.1 Run `deploy` through `workflow_dispatch` on `main` and approve it in the `prod` environment
      (migration, canary, smoke on `/health` and `/ready`, traffic and jobs).
- [x] 8.2 The owner as a user (A-T30), in a one-off run of the `finapp-migrate` job, which already runs
      with `db-url-migrator` (the image's entrypoint is `finapp`; `--args` replaces `migrate`
      only in this run): `gcloud run jobs execute finapp-migrate --region us-east1 --wait
      --args=user,invite,<owner's e-mail>,--owner`. Then the e-mail goes into `iap_members`
      (`TF_IAP_MEMBERS`) and into the OAuth *test users*, as the command reminds you.

## 9. Verification (A-T25's done criterion)

- [x] 9.1 On the phone, open the app, go through IAP and see the empty Início screen.
- [x] 9.2 `/ready` answers 200: the `deploy` smoke test (8.1) already checks `/health` and `/ready` on the
      new revision; to check later, `curl` with the token from
      `gcloud auth print-identity-token --audiences=<IAP client id>` (without a token, IAP returns
      302 or 401).
- [x] 9.3 Run the `finapp-sync` job once: it finishes successfully, with no connections.
- [ ] 9.4 Run the `finapp-backup` job once and check the dump in the bucket. Validate the
      restore on Supabase in a disposable project (`docs/backup.md`, issue #258).
