# One identity per workload, each with only what it needs (ADR-10). Grants are in iam.tf.

locals {
  service_accounts = {
    "finapp-web"        = "Cloud Run service finapp-web (behind IAP)"
    "finapp-sync"       = "Cloud Run job finapp-sync"
    "finapp-migrate"    = "Cloud Run job finapp-migrate"
    "finapp-backup"     = "Cloud Run job finapp-backup (weekly pg_dump to the backups bucket)"
    "scheduler-invoker" = "Cloud Scheduler: starts finapp-sync and finapp-backup"
    "ci-deployer"       = "CI: pushes the image and deploys (main, environment prod)"
    "tf-plan"           = "Terraform plan (CI, read-only)"
    "tf-apply"          = "Terraform apply (CI, environment prod)"
  }
}

resource "google_service_account" "this" {
  for_each = local.service_accounts

  project      = var.project_id
  account_id   = each.key
  display_name = each.value

  depends_on = [google_project_service.this]
}
