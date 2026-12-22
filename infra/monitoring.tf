# NF21: a sync failure is never silent. Cloud Monitoring emails the owner when finapp-sync fails or
# has no successful execution in 26 h (design.md, Observability).

resource "google_monitoring_notification_channel" "owner" {
  project      = var.project_id
  display_name = "finapp owner"
  type         = "email"
  labels = {
    email_address = var.alert_email
  }

  depends_on = [google_project_service.this]
}

locals {
  # Cloud Run job metric (DELTA): one point per finished execution, label result = succeeded|failed.
  sync_executions = "run_googleapis_com:job_completed_execution_count{monitored_resource=\"cloud_run_job\",job_name=\"${google_cloud_run_v2_job.this["finapp-sync"].name}\""
}

# A single condition (alert conditions are billed per condition): a failed execution in the last
# hour OR no succeeded one in 26 h. `or vector(0)` makes "never ran" count as zero successes.
resource "google_monitoring_alert_policy" "sync" {
  project      = var.project_id
  display_name = "finapp-sync failed or stale"
  combiner     = "OR"
  severity     = "ERROR"

  conditions {
    display_name = "finapp-sync: failed execution, or none succeeded in 26 h"

    condition_prometheus_query_language {
      query               = "(sum(increase(${local.sync_executions},result=\"failed\"}[1h])) > 0) or ((sum(increase(${local.sync_executions},result=\"succeeded\"}[26h])) or vector(0)) < 1)"
      duration            = "0s"
      evaluation_interval = "300s"
    }
  }

  documentation {
    content = "finapp-sync failed or has not succeeded in 26 h: check the job executions (R5)."
  }

  notification_channels = [google_monitoring_notification_channel.owner.id]
}
