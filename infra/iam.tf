# Least privilege per identity (ADR-10). Additive *_iam_member only: authoritative *_iam_policy or
# *_iam_binding resources would remove grants made by hand. Grants on the Cloud Run service and
# jobs themselves (invoker, deployer, IAP) live in run.tf.

# Plan: any job of this repository (same-repo pull requests); the identity is read-only.
resource "google_service_account_iam_member" "tf_plan_from_repo" {
  service_account_id = google_service_account.this["tf-plan"].name
  role               = "roles/iam.workloadIdentityUser"
  member             = local.any_job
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

locals {
  tf_plan_project_roles = toset([
    "roles/viewer",
    "roles/iam.securityReviewer",
  ])
  # Scoped to the services this root manages; no Owner or Editor.
  tf_apply_project_roles = toset([
    "roles/iam.serviceAccountAdmin",
    "roles/iam.serviceAccountUser",
    "roles/iam.workloadIdentityPoolAdmin",
    "roles/resourcemanager.projectIamAdmin",
    "roles/serviceusage.serviceUsageAdmin",
    "roles/storage.admin",
    "roles/artifactregistry.admin",
    "roles/secretmanager.admin",
    "roles/run.admin",
    "roles/cloudscheduler.admin",
    "roles/iap.admin",
  ])
}

resource "google_project_iam_member" "tf_plan" {
  for_each = local.tf_plan_project_roles

  project = var.project_id
  role    = each.value
  member  = google_service_account.this["tf-plan"].member
}

resource "google_project_iam_member" "tf_apply" {
  for_each = local.tf_apply_project_roles

  project = var.project_id
  role    = each.value
  member  = google_service_account.this["tf-apply"].member
}

# The state lock is an object write, so plan needs objectAdmin on the state bucket (only there).
resource "google_storage_bucket_iam_member" "tf_plan_state" {
  bucket = google_storage_bucket.tfstate.name
  role   = "roles/storage.objectAdmin"
  member = google_service_account.this["tf-plan"].member
}
