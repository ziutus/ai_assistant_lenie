# The shopping list on the phone, deployed with Infrastructure Manager (it owns the state).
# The NAS writes the week's list to Firestore; the page on Firebase Hosting (web_shopping/) reads it and
# writes back only what was changed on the phone. Terraform creates the database, its rules and the site.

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
  description = "Your GCP project, passed with --input-values."
  type        = string
}

variable "owner_email" {
  description = "The only Google account that may read and tick the list."
  type        = string
}

variable "region" {
  type    = string
  default = "europe-west1"
}

variable "site_id" {
  description = "Hosting site name, unique across all of Firebase; the address is <site_id>.web.app."
  type        = string
  default     = "lenie-zakupy"
}

provider "google-beta" {
  project               = var.project_id
  user_project_override = true
}

# A database of its own: the NAS may write here and nowhere else.
resource "google_firestore_database" "shopping" {
  provider    = google-beta
  project     = var.project_id
  name        = "shopping"
  location_id = var.region
  type        = "FIRESTORE_NATIVE"
}

resource "google_firebaserules_ruleset" "shopping" {
  provider = google-beta
  project  = var.project_id

  source {
    files {
      name    = "firestore.rules"
      content = templatefile("${path.module}/firestore.rules.tftpl", { owner_email = var.owner_email })
    }
  }
}

resource "google_firebaserules_release" "shopping" {
  provider     = google-beta
  project      = var.project_id
  name         = "cloud.firestore/${google_firestore_database.shopping.name}"
  ruleset_name = google_firebaserules_ruleset.shopping.name
}

# Firebase itself was added by ../landing; a web app is what Hosting's /__/firebase/init.json describes.
resource "google_firebase_web_app" "shopping" {
  provider     = google-beta
  project      = var.project_id
  display_name = "Lenie: lista zakupów"
}

resource "google_firebase_hosting_site" "shopping" {
  provider = google-beta
  project  = var.project_id
  site_id  = var.site_id
  app_id   = google_firebase_web_app.shopping.app_id
}

output "url" {
  value = google_firebase_hosting_site.shopping.default_url
}
