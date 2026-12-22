# Identifiers come from a git-ignored terraform.tfvars (local) or TF_VAR_* secrets (CI).
# Never commit real values (ADR-10).

variable "project_id" {
  description = "ID of the dedicated Google Cloud project (ADR-01), created by hand in the bootstrap."
  type        = string
}

variable "region" {
  description = "Region of every regional resource (ADR-11)."
  type        = string
  default     = "us-east1"
}

variable "state_bucket_name" {
  description = "Globally unique name of the bucket that holds the Terraform state."
  type        = string
}

variable "github_repository" {
  description = "GitHub repository as owner/name, used in the OIDC subjects; the numeric ids pin it."
  type        = string
}

variable "github_repository_id" {
  description = "Numeric id of the repository (gh api repos/OWNER/REPO --jq .id)."
  type        = string
}

variable "github_owner_id" {
  description = "Numeric id of the repository owner (gh api repos/OWNER/REPO --jq .owner.id)."
  type        = string
}

variable "iap_members" {
  description = "Google accounts allowed through IAP (owner and guests); each also needs a row in users."
  type        = list(string)

  validation {
    condition     = alltrue([for e in var.iap_members : can(regex("^[^@:\\s]+@[^@:\\s]+$", e))])
    error_message = "iap_members holds plain email addresses (no user: prefix)."
  }
}

variable "alert_email" {
  description = "Owner email for the sync and budget alerts (NF21, NF23); a GitHub secret, never committed."
  type        = string

  validation {
    condition     = can(regex("^[^@:\\s]+@[^@:\\s]+$", var.alert_email))
    error_message = "alert_email is a plain email address."
  }
}

variable "billing_account_id" {
  description = "Billing account of the project (XXXXXX-XXXXXX-XXXXXX). Empty: no budget from Terraform (README)."
  type        = string
  default     = ""
}
