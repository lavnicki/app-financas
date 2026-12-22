# One image for the web service and both jobs (ADR-04); CI pushes it (A-T24).
resource "google_artifact_registry_repository" "finapp" {
  project       = var.project_id
  location      = var.region
  repository_id = "finapp"
  format        = "DOCKER"
  description   = "Container images of finapp (web service and jobs)."

  cleanup_policies {
    id     = "keep-recent-versions"
    action = "KEEP"
    most_recent_versions {
      keep_count = 10
    }
  }

  cleanup_policies {
    id     = "delete-old-untagged"
    action = "DELETE"
    condition {
      tag_state  = "UNTAGGED"
      older_than = "604800s" # 7 days
    }
  }

  depends_on = [google_project_service.this]
}
