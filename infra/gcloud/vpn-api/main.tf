# Public entry for starting and stopping the VPN relay (ADR-023) from a phone, deployed with
# Infrastructure Manager. No backend block: Infrastructure Manager owns the state.
# The relay VM and the control function stay in ../terraform/ (CLI); this only reads the function.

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

data "google_cloudfunctions2_function" "control" {
  name     = var.function_name
  location = var.function_region
}

# The gateway checks the key, then calls the private function as its own account.
# The account comes from ../bootstrap/vpn-api.sh, the key from ../bootstrap/vpn-api-phone.sh
# (not created here: it would land in the state).
locals {
  gateway_account = "vpn-relay-gateway@${var.project_id}.iam.gserviceaccount.com"
}

resource "google_cloud_run_v2_service_iam_member" "gateway_invokes_control" {
  name   = data.google_cloudfunctions2_function.control.service_config[0].service
  role   = "roles/run.invoker"
  member = "serviceAccount:${local.gateway_account}"
}

resource "google_api_gateway_api" "vpn_relay" {
  provider = google-beta
  api_id   = "vpn-relay"
}

# A config cannot be edited: a changed spec creates a new one and moves the gateway to it.
resource "google_api_gateway_api_config" "vpn_relay" {
  provider             = google-beta
  api                  = google_api_gateway_api.vpn_relay.api_id
  api_config_id_prefix = "vpn-relay-"

  openapi_documents {
    document {
      path = "openapi.yaml"
      contents = base64encode(templatefile("${path.module}/openapi.yaml.tftpl", {
        function_uri = data.google_cloudfunctions2_function.control.service_config[0].uri
      }))
    }
  }

  gateway_config {
    backend_config {
      google_service_account = local.gateway_account
    }
  }

  lifecycle {
    create_before_destroy = true
  }
}

resource "google_api_gateway_gateway" "vpn_relay" {
  provider   = google-beta
  gateway_id = "vpn-relay"
  region     = var.region
  api_config = google_api_gateway_api_config.vpn_relay.id
}

output "vpn_control_url" {
  value = "https://${google_api_gateway_gateway.vpn_relay.default_hostname}/vpn"
}
