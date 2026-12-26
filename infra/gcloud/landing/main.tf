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

variable "domain" {
  type    = string
  default = "lenie-ai.eu"
}

# The DNS records these ask for are added by hand in Cloudflare (DNS only, never proxied).
# wait_dns_verification stays off so the apply does not hang on records that are not there yet.
resource "google_firebase_hosting_custom_domain" "www" {
  provider              = google-beta
  project               = google_firebase_project.default.project
  site_id               = google_firebase_hosting_site.landing.site_id
  custom_domain         = "www.${var.domain}"
  wait_dns_verification = false
}

resource "google_firebase_hosting_custom_domain" "apex" {
  provider              = google-beta
  project               = google_firebase_project.default.project
  site_id               = google_firebase_hosting_site.landing.site_id
  custom_domain         = var.domain
  redirect_target       = google_firebase_hosting_custom_domain.www.custom_domain
  wait_dns_verification = false
}

output "test_url" {
  value = google_firebase_hosting_site.landing.default_url
}
