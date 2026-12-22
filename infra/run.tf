# Cloud Run service finapp-web behind IAP (ADR-01) and the jobs finapp-sync, finapp-migrate and
# finapp-backup (ADR-04, ADR-12, RK3). One image for all four; CI owns it (A-T24), so Terraform
# ignores the image.

data "google_project" "this" {
  project_id = var.project_id
}

locals {
  web_name = "finapp-web"
  # IAP directly on Cloud Run: the JWT audience is the service path (web/auth.py).
  iap_audience = "/projects/${data.google_project.this.number}/locations/${var.region}/services/${local.web_name}"

  # Each workload gets, as env vars, exactly the secrets it may read (iam.tf, secret_readers).
  secret_env = {
    "db-url-app"           = "FINAPP_DB_URL"
    "db-url-sync"          = "FINAPP_DB_URL"
    "db-url-migrator"      = "FINAPP_DB_URL"
    "db-url-backup"        = "FINAPP_DB_URL"
    "pluggy-client-id"     = "FINAPP_PLUGGY_CLIENT_ID"
    "pluggy-client-secret" = "FINAPP_PLUGGY_CLIENT_SECRET"
    "resend-api-key"       = "FINAPP_RESEND_API_KEY"
  }

  jobs = {
    "finapp-sync"    = { args = ["sync"], timeout = "900s" }
    "finapp-migrate" = { args = ["migrate"], timeout = "600s" }
    "finapp-backup"  = { args = ["backup"], timeout = "900s" }
  }
}

resource "google_cloud_run_v2_service" "web" {
  name                = local.web_name
  location            = var.region
  project             = var.project_id
  deletion_protection = false
  ingress             = "INGRESS_TRAFFIC_ALL"
  iap_enabled         = true

  # ADR-01: one instance for the whole service, also while a canary revision exists (A-T24).
  scaling {
    max_instance_count = 1
  }

  template {
    service_account = google_service_account.this["finapp-web"].email

    # ADR-01: scale to zero, never more than one instance.
    scaling {
      min_instance_count = 0
      max_instance_count = 1
    }

    containers {
      # Public placeholder on 8080 (the default port); CI deploys the real image (`finapp serve`).
      image = "us-docker.pkg.dev/cloudrun/container/hello"

      resources {
        limits = {
          cpu    = "1"
          memory = "512Mi"
        }
        # Request-based billing: CPU only while a request is served (ADR-01).
        cpu_idle          = true
        startup_cpu_boost = true
      }

      # Explicit, never the default (#133): prod refuses X-Dev-User.
      env {
        name  = "FINAPP_ENV"
        value = "prod"
      }
      env {
        name  = "FINAPP_IAP_AUDIENCE"
        value = local.iap_audience
      }

      dynamic "env" {
        for_each = toset(local.secret_readers["finapp-web"])
        content {
          name = local.secret_env[env.value]
          value_source {
            secret_key_ref {
              secret  = google_secret_manager_secret.this[env.value].secret_id
              version = "latest"
            }
          }
        }
      }
    }
  }

  lifecycle {
    # CI owns the image and the rollout (canary tag, then to-latest; A-T24).
    ignore_changes = [
      template[0].containers[0].image,
      traffic,
      client,
      client_version,
      launch_stage,
    ]
  }

  depends_on = [google_project_service.this, google_secret_manager_secret_iam_member.runtime]
}

resource "google_cloud_run_v2_job" "this" {
  for_each = local.jobs

  name                = each.key
  location            = var.region
  project             = var.project_id
  deletion_protection = false

  template {
    task_count  = 1
    parallelism = 1

    template {
      service_account = google_service_account.this[each.key].email
      # ADR-04: no platform retry; the next scheduled run is the retry.
      max_retries = 0
      timeout     = each.value.timeout

      containers {
        # Public placeholder (default 1 CPU, 512Mi); CI replaces it on every deploy.
        image = "us-docker.pkg.dev/cloudrun/container/job:latest"
        args  = each.value.args

        # Explicit, never the default (#133).
        env {
          name  = "FINAPP_ENV"
          value = "prod"
        }

        dynamic "env" {
          for_each = each.key == "finapp-backup" ? [google_storage_bucket.backups.name] : []
          content {
            name  = "FINAPP_BACKUP_BUCKET"
            value = env.value
          }
        }

        dynamic "env" {
          for_each = toset(local.secret_readers[each.key])
          content {
            name = local.secret_env[env.value]
            value_source {
              secret_key_ref {
                secret  = google_secret_manager_secret.this[env.value].secret_id
                version = "latest"
              }
            }
          }
        }
      }
    }
  }

  lifecycle {
    ignore_changes = [
      template[0].template[0].containers[0].image,
      client,
      client_version,
      launch_stage,
    ]
  }

  depends_on = [google_project_service.this, google_secret_manager_secret_iam_member.runtime]
}

# IAP forwards requests with its own service agent (bootstrap creates it, README).
resource "google_cloud_run_v2_service_iam_member" "iap_invoker" {
  project  = var.project_id
  location = google_cloud_run_v2_service.web.location
  name     = google_cloud_run_v2_service.web.name
  role     = "roles/run.invoker"
  member   = "serviceAccount:service-${data.google_project.this.number}@gcp-sa-iap.iam.gserviceaccount.com"
}

# Who passes IAP: only the invited accounts (the app still checks the users table, R18), plus the
# CI deployer for the canary smoke test (A-T24): with no user row it only reaches /healthz, /readyz.
resource "google_iap_web_cloud_run_service_iam_member" "members" {
  for_each = merge(
    { for e in toset(var.iap_members) : e => "user:${e}" },
    { "ci-deployer" = google_service_account.this["ci-deployer"].member },
  )

  project                = var.project_id
  location               = google_cloud_run_v2_service.web.location
  cloud_run_service_name = google_cloud_run_v2_service.web.name
  role                   = "roles/iap.httpsResourceAccessor"
  member                 = each.value
}

moved {
  from = google_cloud_run_v2_job_iam_member.scheduler_invoker
  to   = google_cloud_run_v2_job_iam_member.scheduler_invoker["finapp-sync"]
}

# Only the scheduler starts the sync and backup jobs.
resource "google_cloud_run_v2_job_iam_member" "scheduler_invoker" {
  for_each = toset(["finapp-sync", "finapp-backup"])

  project  = var.project_id
  location = google_cloud_run_v2_job.this[each.value].location
  name     = google_cloud_run_v2_job.this[each.value].name
  role     = "roles/run.invoker"
  member   = google_service_account.this["scheduler-invoker"].member
}

# CI deploys the service and both jobs, and executes finapp-migrate (A-T24).
resource "google_cloud_run_v2_service_iam_member" "deployer" {
  project  = var.project_id
  location = google_cloud_run_v2_service.web.location
  name     = google_cloud_run_v2_service.web.name
  role     = "roles/run.developer"
  member   = google_service_account.this["ci-deployer"].member
}

resource "google_cloud_run_v2_job_iam_member" "deployer" {
  for_each = google_cloud_run_v2_job.this

  project  = var.project_id
  location = each.value.location
  name     = each.value.name
  role     = "roles/run.developer"
  member   = google_service_account.this["ci-deployer"].member
}
