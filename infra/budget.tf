# NF23: US$ 1/month budget (USD must be the billing account currency), emails at 50%, 90%, 100% and
# at a forecast of 100%. A budget lives on the billing account, outside the project roles of tf-apply:
# with billing_account_id empty it is skipped and the owner creates it by hand (README).

resource "google_billing_budget" "this" {
  count = var.billing_account_id == "" ? 0 : 1

  billing_account = var.billing_account_id
  display_name    = "finapp (US$ 1/month)"

  budget_filter {
    projects = ["projects/${data.google_project.this.number}"]
  }

  amount {
    specified_amount {
      currency_code = "USD"
      units         = "1"
    }
  }

  dynamic "threshold_rules" {
    for_each = [0.5, 0.9, 1.0]
    content {
      threshold_percent = threshold_rules.value
    }
  }

  threshold_rules {
    threshold_percent = 1.0
    spend_basis       = "FORECASTED_SPEND"
  }

  all_updates_rule {
    monitoring_notification_channels = [google_monitoring_notification_channel.owner.id]
    # Billing admins of the account are emailed too.
    disable_default_iam_recipients = false
  }
}
