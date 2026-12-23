# NF23: R$ 6/month, about US$ 1 (BRL billing account), emails at 50/90/100% and a 100% forecast. It lives on the
# billing account, outside tf-apply's project roles: empty billing_account_id = by hand (README).

resource "google_billing_budget" "this" {
  count = var.billing_account_id == "" ? 0 : 1

  billing_account = var.billing_account_id
  display_name    = "finapp R$6 (~US$1)"

  budget_filter {
    projects = ["projects/${data.google_project.this.number}"]
  }

  amount {
    specified_amount {
      currency_code = "BRL"
      units         = "6"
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
