# Cloud ingest buffer (ADR-042), deployed with Infrastructure Manager.
# No backend block: Infrastructure Manager owns the state.

terraform {
  required_version = ">= 1.16.5"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.27"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

# Captured page text and HTML, waiting for the NAS to pull it.
resource "google_storage_bucket" "content" {
  # The deployment service account may only manage buckets named "<project>-ingest*".
  name     = "${var.project_id}-ingest-content"
  location = var.region

  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"

  lifecycle_rule {
    condition {
      age = var.content_retention_days
    }
    action {
      type = "Delete"
    }
  }
}

# Metadata of captured documents. A named database, so the buffer's access can be narrowed to it.
resource "google_firestore_database" "ingest" {
  name        = "ingest"
  location_id = var.region
  type        = "FIRESTORE_NATIVE"

  delete_protection_state = "DELETE_PROTECTION_ENABLED"
}
