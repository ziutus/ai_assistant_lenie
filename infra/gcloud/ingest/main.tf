# Cloud ingest buffer (ADR-042), deployed with Infrastructure Manager.
# No backend block: Infrastructure Manager owns the state.

terraform {
  required_version = ">= 1.16.5"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.27"
    }
    google-beta = { # API Gateway exists only here
      source  = "hashicorp/google-beta"
      version = "~> 6.27"
    }
    archive = {
      source  = "hashicorp/archive"
      version = "~> 2.7"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

provider "google-beta" {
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

# url_add. The service accounts and their project roles come from ../bootstrap/ingest.sh.
locals {
  function_account = "ingest-function@${var.project_id}.iam.gserviceaccount.com"
  build_account    = "projects/${var.project_id}/serviceAccounts/ingest-build@${var.project_id}.iam.gserviceaccount.com"
}

resource "google_storage_bucket_iam_member" "function_writes_content" {
  bucket = google_storage_bucket.content.name
  role   = "roles/storage.objectCreator"
  member = "serviceAccount:${local.function_account}"
}

resource "google_storage_bucket_iam_member" "nas_reads_content" {
  bucket = google_storage_bucket.content.name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:ingest-nas@${var.project_id}.iam.gserviceaccount.com"
}

resource "google_storage_bucket" "source" {
  name     = "${var.project_id}-ingest-source"
  location = var.region

  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
}

# The sources lie next to this file: gcloud on Windows uploads a subdirectory as files with "\\" in
# their names, which Terraform cannot read.
data "archive_file" "function" {
  type        = "zip"
  output_path = "${path.module}/.build/url-add.zip"

  source {
    filename = "main.py"
    content  = file("${path.module}/url_add.py")
  }
  source {
    filename = "requirements.txt"
    content  = file("${path.module}/requirements-url-add.txt")
  }
}

resource "google_storage_bucket_object" "function" {
  # A new name for every change of the code, so the function is redeployed.
  name   = "url-add-${data.archive_file.function.output_md5}.zip"
  bucket = google_storage_bucket.source.name
  source = data.archive_file.function.output_path
}

# Private: only the API Gateway's account may call it (gateway.tf).
resource "google_cloudfunctions2_function" "url_add" {
  name     = "ingest-url-add"
  location = var.region

  build_config {
    runtime         = "python312"
    entry_point     = "url_add"
    service_account = local.build_account
    source {
      storage_source {
        bucket = google_storage_bucket.source.name
        object = google_storage_bucket_object.function.name
      }
    }
  }

  service_config {
    service_account_email = local.function_account
    available_memory      = "256M"
    timeout_seconds       = 30
    max_instance_count    = 2
    environment_variables = {
      BUCKET_NAME        = google_storage_bucket.content.name
      FIRESTORE_DATABASE = google_firestore_database.ingest.name
    }
  }
}

output "url_add_uri" {
  value = google_cloudfunctions2_function.url_add.service_config[0].uri
}
