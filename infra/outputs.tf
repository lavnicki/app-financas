# Names only; nothing here is a credential.

output "registry_url" {
  description = "Docker registry path; images are <registry_url>/<image>:<tag>."
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.finapp.repository_id}"
}

output "workload_identity_provider" {
  description = "Input workload_identity_provider of google-github-actions/auth (a GitHub secret)."
  value       = google_iam_workload_identity_pool_provider.github.name
}

output "service_accounts" {
  description = "Service account emails by id (GitHub secrets, never committed)."
  value       = { for k, sa in google_service_account.this : k => sa.email }
}

output "web_url" {
  description = "URL of finapp-web (behind IAP)."
  value       = google_cloud_run_v2_service.web.uri
}

output "iap_audience" {
  description = "Audience of the IAP JWT (FINAPP_IAP_AUDIENCE of finapp-web)."
  value       = local.iap_audience
}
