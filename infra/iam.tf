# Least privilege per identity (ADR-10). Additive *_iam_member only: authoritative *_iam_policy or
# *_iam_binding resources would remove grants made by hand. Grants on the Cloud Run service and
# jobs themselves (invoker, deployer, IAP) live in run.tf.

# Plan: only jobs in the plan environment (owner approval per run); the identity is read-only.
resource "google_service_account_iam_member" "tf_plan_from_repo" {
  service_account_id = google_service_account.this["tf-plan"].name
  role               = "roles/iam.workloadIdentityUser"
  member             = local.subject_plan
}

# Apply and deploy: only jobs in the prod environment, and the provider accepts those only from
# refs/heads/main (wif.tf), so both stay on main with the owner's approval.
resource "google_service_account_iam_member" "prod_only" {
  for_each = toset(["tf-apply", "ci-deployer"])

  service_account_id = google_service_account.this[each.value].name
  role               = "roles/iam.workloadIdentityUser"
  member             = local.subject_prod
}

# Runtime identities: each one reads only its own secrets.
locals {
  secret_readers = {
    "finapp-web"     = ["db-url-app", "pluggy-client-id", "pluggy-client-secret"]
    "finapp-sync"    = ["db-url-sync", "pluggy-client-id", "pluggy-client-secret", "resend-api-key"]
    "finapp-migrate" = ["db-url-migrator"]
    "finapp-backup"  = ["db-url-backup"]
  }
  secret_grants = merge([
    for sa, ids in local.secret_readers : { for id in ids : "${sa}/${id}" => { sa = sa, id = id } }
  ]...)
}

resource "google_secret_manager_secret_iam_member" "runtime" {
  for_each = local.secret_grants

  project   = var.project_id
  secret_id = google_secret_manager_secret.this[each.value.id].secret_id
  role      = "roles/secretmanager.secretAccessor"
  member    = google_service_account.this[each.value.sa].member
}

# No logging role: Cloud Run collects stdout/stderr itself.

# CI deployer: pushes the image and acts as the runtime identities.
resource "google_artifact_registry_repository_iam_member" "deployer_push" {
  project    = var.project_id
  location   = google_artifact_registry_repository.finapp.location
  repository = google_artifact_registry_repository.finapp.name
  role       = "roles/artifactregistry.writer"
  member     = google_service_account.this["ci-deployer"].member
}

resource "google_service_account_iam_member" "deployer_acts_as" {
  for_each = toset(keys(local.secret_readers))

  service_account_id = google_service_account.this[each.value].name
  role               = "roles/iam.serviceAccountUser"
  member             = google_service_account.this["ci-deployer"].member
}

# Project roles of tf-plan/tf-apply: owner bootstrap (README); tf-apply has no projectIamAdmin.

# Secrets metadata and IAM, no versions.access (ADR-10); tf-apply only reads this role (roleViewer).
resource "google_project_iam_custom_role" "secrets_admin" {
  project     = var.project_id
  role_id     = "finappSecretsAdmin"
  title       = "finapp secrets admin (no values)"
  description = "Creates and deletes secret containers and manages their IAM; never reads a value."
  permissions = [for p in ["create", "delete", "get", "list", "update", "getIamPolicy", "setIamPolicy"] : "secretmanager.secrets.${p}"]
}

# Plan reads the state; it may write or delete only the backend lock object.
resource "google_storage_bucket_iam_member" "tf_plan_state_read" {
  bucket = google_storage_bucket.tfstate.name
  role   = "roles/storage.objectViewer"
  member = google_service_account.this["tf-plan"].member
}

resource "google_storage_bucket_iam_member" "tf_plan_state_lock" {
  bucket = google_storage_bucket.tfstate.name
  role   = "roles/storage.objectAdmin"
  member = google_service_account.this["tf-plan"].member

  condition {
    title      = "tflock-only"
    expression = "resource.name.endsWith(\".tflock\")"
  }
}
