# Fallback image builds (Cloud Build + Artifact Registry), deployed with Infrastructure Manager.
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

# Images are only needed until the NAS has copied them to its own registry.
resource "google_artifact_registry_repository" "images" {
  repository_id = "lenie-images"
  location      = var.region
  format        = "DOCKER"

  cleanup_policies {
    id     = "delete-old"
    action = "DELETE"
    condition {
      older_than = "1209600s" # 14 days
    }
  }
  cleanup_policies {
    id     = "keep-recent"
    action = "KEEP"
    most_recent_versions {
      keep_count = 2
    }
  }
}

# Source archives uploaded by `gcloud builds submit`.
resource "google_storage_bucket" "source" {
  name     = "${var.project_id}-images-source"
  location = var.region

  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"

  lifecycle_rule {
    condition {
      age = 7
    }
    action {
      type = "Delete"
    }
  }
}

# On-demand builds: from GitHub Actions when GHCR fails, or by hand.
resource "google_workflows_workflow" "build_image" {
  name            = "build-image"
  region          = var.region
  service_account = "projects/${var.project_id}/serviceAccounts/images-workflow@${var.project_id}.iam.gserviceaccount.com"
  source_contents = file("${path.module}/build-image.yaml")
}
