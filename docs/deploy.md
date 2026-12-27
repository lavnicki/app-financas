# Deploy (ADR-12, F-ADR-05)

The workflow `.github/workflows/deploy.yml` runs after a green `ci` on `main` (`workflow_run`) or
through `workflow_dispatch`, in the `prod` environment (owner approval). Without
`vars.GCP_WIF_PROVIDER` it is skipped, but do not remove the variable to suspend a deploy: `infra.yml`
depends on it and would also stop running plan and apply. To suspend, reject the run in `prod`.

Every merge to `main` opens a deploy waiting for approval, including one that only changes documentation.
The deploy publishes the whole SHA, so only reject it if the difference between the SHA **in production**
and the candidate is only documentation; an earlier deploy may have failed or been cancelled, and its fix is
not out yet.

## Steps

1. **Gate:** the `quality` and `db` CI jobs must be green **on the same SHA**; otherwise it fails before the build.
2. Build and push the image to Artifact Registry; from here on everything uses the **digest**.
3. `finapp-migrate` points to the digest and runs with `--wait`; failure = nothing is deployed.
4. `finapp-web` is deployed with `--no-traffic --tag canary`.
5. Smoke test of `/health` and `/ready` on the `canary` URL, with an ID token from `ci-deployer`
   (audience = IAP OAuth client, secret `IAP_CLIENT_ID`). If it fails, the job exits with 1 and the traffic
   does **not** move (the canary revision stays without traffic).
6. `update-traffic --to-latest` sends 100% to the new revision.
7. `finapp-sync` and `finapp-backup` point to the same digest.

## Configuration

| Where | Name | Use |
|---|---|---|
| repository variable | `GCP_WIF_PROVIDER`, `CI_DEPLOYER_SA` | WIF and e-mail of the `ci-deployer` SA (Terraform outputs) |
| `prod` environment secret | `GCP_PROJECT_ID`, `IAP_CLIENT_ID` | project; IAP OAuth client |

## Manual rollback

Migrations are additive (the previous revision has to keep working with the new schema).
To send the traffic back to the previous revision:

```
gcloud run revisions list --service finapp-web --region us-east1
PREVIOUS_REVISION=finapp-web-00001-abc  # replace with the previous revision's name, from the list above
gcloud run services update-traffic finapp-web --region us-east1 --to-revisions="${PREVIOUS_REVISION}=100"
```

Then fix it and deploy again (the next run with `--to-latest` goes back to the normal flow). If
`finapp-sync` or `finapp-backup` also need to go back: `gcloud run jobs update <job> --region us-east1 --image "${PREVIOUS_DIGEST}"`.
