# Weekly pg_dump (RK3). The job writes `AAAA-MM-DD.dump`; objects older than 8 weeks are deleted.
# Backups hold the whole database, so the bucket is private, uniform and never public.
resource "google_storage_bucket" "backups" {
  name                        = "${var.project_id}-finapp-backups"
  project                     = var.project_id
  location                    = var.region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"

  lifecycle_rule {
    condition {
      age = 57 # 8 weekly dumps, plus a day of margin
    }
    action {
      type = "Delete"
    }
  }

  depends_on = [google_project_service.this]
}

# Create only: the job cannot read, overwrite or delete earlier dumps.
resource "google_storage_bucket_iam_member" "backup_writer" {
  bucket = google_storage_bucket.backups.name
  role   = "roles/storage.objectCreator"
  member = google_service_account.this["finapp-backup"].member
}
