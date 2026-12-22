# finapp-sync 4x a day in Sao Paulo time (ADR-04).
resource "google_cloud_scheduler_job" "sync" {
  name             = "finapp-sync"
  project          = var.project_id
  region           = var.region
  schedule         = "0 6,11,16,21 * * *"
  time_zone        = "America/Sao_Paulo"
  attempt_deadline = "320s"
  # No retry_config: the default is no retries (ADR-04, the next run is the retry); the API drops
  # an explicit 0, which would show as drift on every plan.

  http_target {
    http_method = "POST"
    uri         = "https://run.googleapis.com/v2/projects/${var.project_id}/locations/${var.region}/jobs/${google_cloud_run_v2_job.this["finapp-sync"].name}:run"

    oauth_token {
      service_account_email = google_service_account.this["scheduler-invoker"].email
      scope                 = "https://www.googleapis.com/auth/cloud-platform"
    }
  }

  depends_on = [google_project_service.this, google_cloud_run_v2_job_iam_member.scheduler_invoker]
}

# finapp-backup every Sunday at 03:00 (RK3): pg_dump to the backups bucket.
resource "google_cloud_scheduler_job" "backup" {
  name             = "finapp-backup"
  project          = var.project_id
  region           = var.region
  schedule         = "0 3 * * 0"
  time_zone        = "America/Sao_Paulo"
  attempt_deadline = "320s"
  # No retry_config, as in the sync job: the default is no retries (the next Sunday is the retry);
  # the API drops an explicit 0, which would show as drift on every plan.

  http_target {
    http_method = "POST"
    uri         = "https://run.googleapis.com/v2/projects/${var.project_id}/locations/${var.region}/jobs/${google_cloud_run_v2_job.this["finapp-backup"].name}:run"

    oauth_token {
      service_account_email = google_service_account.this["scheduler-invoker"].email
      scope                 = "https://www.googleapis.com/auth/cloud-platform"
    }
  }

  depends_on = [google_project_service.this, google_cloud_run_v2_job_iam_member.scheduler_invoker]
}
