# Push notifications (Workflows -> Pushover), deployed with Infrastructure Manager.
# No backend block: Infrastructure Manager owns the state.
# The service account and the secrets come from ../bootstrap/notify.sh.

terraform {
  required_version = ">= 1.16.5"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.27"
    }
  }
}

variable "project_id" {
  description = "Your GCP project, passed with --input-values=project_id=..."
  type        = string
}

variable "region" {
  type    = string
  default = "europe-west1"
}

provider "google" {
  project = var.project_id
  region  = var.region
}

resource "google_workflows_workflow" "notify" {
  name            = "notify"
  region          = var.region
  service_account = "projects/${var.project_id}/serviceAccounts/notify-workflow@${var.project_id}.iam.gserviceaccount.com"
  source_contents = file("${path.module}/notify.yaml")
  # Call logs would contain the Pushover keys in plain text.
  call_log_level = "LOG_NONE"
}
