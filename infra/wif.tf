# GitHub Actions OIDC -> Google Cloud, without keys (ADR-10).

resource "google_iam_workload_identity_pool" "github" {
  project                   = var.project_id
  workload_identity_pool_id = "github"
  display_name              = "GitHub Actions"
  description               = "OIDC tokens from GitHub Actions"

  depends_on = [google_project_service.this]
}

resource "google_iam_workload_identity_pool_provider" "github" {
  project                            = var.project_id
  workload_identity_pool_id          = google_iam_workload_identity_pool.github.workload_identity_pool_id
  workload_identity_pool_provider_id = "finapp"
  display_name                       = "finapp repository"

  oidc {
    issuer_uri = "https://token.actions.githubusercontent.com"
  }

  attribute_mapping = {
    "google.subject"                = "assertion.sub"
    "attribute.repository"          = "assertion.repository"
    "attribute.repository_id"       = "assertion.repository_id"
    "attribute.repository_owner_id" = "assertion.repository_owner_id"
    "attribute.ref"                 = "assertion.ref"
  }

  # Numeric ids: a repository recreated with the same name, or a fork, does not match.
  # A token for the prod environment is only accepted from main (ADR-10): an approved prod job on
  # another branch gets no token at all. Jobs in the plan environment (PRs) are not affected.
  attribute_condition = join(" && ", [
    "assertion.repository_id == \"${var.github_repository_id}\"",
    "assertion.repository_owner_id == \"${var.github_owner_id}\"",
    "(!assertion.sub.endsWith(\":environment:prod\") || assertion.ref == \"refs/heads/main\")",
  ])
}

# Principals used by iam.tf (A-T23b).
locals {
  pool        = google_iam_workload_identity_pool.github.name
  subject_url = "principal://iam.googleapis.com/${local.pool}/subject"
  # Immutable GitHub OIDC subject: repo:<owner>@<owner_id>/<repo>@<repo_id>:...
  # Check: gh api repos/OWNER/REPO/actions/oidc/customization/sub (sub_claim_prefix).
  repo_parts = split("/", var.github_repository)
  sub_prefix = "repo:${local.repo_parts[0]}@${var.github_owner_id}/${local.repo_parts[1]}@${var.github_repository_id}"
  # Only jobs in the prod environment (owner approval): terraform apply and deploy (ADR-10).
  subject_prod = "${local.subject_url}/${local.sub_prefix}:environment:prod"
  # Only jobs in the plan environment (owner approves each PR run): terraform plan (ADR-10).
  subject_plan = "${local.subject_url}/${local.sub_prefix}:environment:plan"
}
