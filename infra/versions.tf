# Remote state lives in a GCS bucket that this root creates itself (state.tf).
# The bucket name is passed at init time and never committed:
#   terraform init -backend-config="bucket=<state-bucket>"
terraform {
  required_version = ">= 1.9"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 7.0"
    }
  }

  backend "gcs" {
    prefix = "finapp/infra"
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}
