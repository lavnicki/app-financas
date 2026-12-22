# Containers only (ADR-10). The owner adds the values outside Terraform, in their own terminal:
#   gcloud secrets versions add <id> --data-file=-
# Who reads each secret is in iam.tf: each service account only its own (A-T23b).
locals {
  secret_ids = toset([
    "pluggy-client-id",
    "pluggy-client-secret",
    "db-url-app",
    "db-url-sync",
    "db-url-migrator",
    "db-url-backup",
    "resend-api-key",
  ])
}

resource "google_secret_manager_secret" "this" {
  for_each = local.secret_ids

  project   = var.project_id
  secret_id = each.value

  replication {
    auto {}
  }

  depends_on = [google_project_service.this]
}
