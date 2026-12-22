resource "google_storage_bucket" "tfstate" {
  name     = var.state_bucket_name
  project  = var.project_id
  location = var.region

  storage_class               = "STANDARD"
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = false

  versioning {
    enabled = true
  }

  # Keep the live state plus 10 archived versions: an archived one goes once 11 newer exist.
  lifecycle_rule {
    condition {
      num_newer_versions = 11
      with_state         = "ARCHIVED"
    }
    action {
      type = "Delete"
    }
  }

  # This root manages its own backend bucket: never destroy it.
  lifecycle {
    prevent_destroy = true
  }

  depends_on = [google_project_service.this]
}
