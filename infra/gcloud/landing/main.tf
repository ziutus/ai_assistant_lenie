# Landing page hosting (Firebase Hosting), deployed with Infrastructure Manager.
# No backend block: Infrastructure Manager owns the state.
# Terraform creates the site only; the files are uploaded with `firebase deploy` (web_landing_page/).

terraform {
  required_version = ">= 1.16.5"

  required_providers {
    google-beta = {
      source  = "hashicorp/google-beta"
      version = "~> 6.27"
    }
  }
}

variable "project_id" {
  description = "Your GCP project, passed with --input-values=project_id=..."
  type        = string
}

variable "site_id" {
  description = "Hosting site name, unique across all of Firebase; the test address is <site_id>.web.app."
  type        = string
  default     = "lenie-ai"
}

provider "google-beta" {
  project               = var.project_id
  user_project_override = true
}

# Cannot be undone: destroying this resource leaves Firebase in the project.
resource "google_firebase_project" "default" {
  provider = google-beta
  project  = var.project_id
}

resource "google_firebase_hosting_site" "landing" {
  provider = google-beta
  project  = google_firebase_project.default.project
  site_id  = var.site_id
}

output "test_url" {
  value = google_firebase_hosting_site.landing.default_url
}
