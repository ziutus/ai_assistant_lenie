# Public entry of the buffer: API Gateway checks the key, then calls the private function as its own account.
# The key is not created here (it would land in the state): ../bootstrap/ingest-key.sh.

locals {
  gateway_account = "ingest-gateway@${var.project_id}.iam.gserviceaccount.com"
}

resource "google_cloud_run_v2_service_iam_member" "gateway_invokes_url_add" {
  name   = google_cloudfunctions2_function.url_add.service_config[0].service
  role   = "roles/run.invoker"
  member = "serviceAccount:${local.gateway_account}"
}

resource "google_api_gateway_api" "ingest" {
  provider = google-beta
  api_id   = "ingest"
}

# A config cannot be edited: a changed spec creates a new one and moves the gateway to it.
resource "google_api_gateway_api_config" "ingest" {
  provider             = google-beta
  api                  = google_api_gateway_api.ingest.api_id
  api_config_id_prefix = "ingest-"

  openapi_documents {
    document {
      path = "openapi.yaml"
      contents = base64encode(templatefile("${path.module}/openapi.yaml.tftpl", {
        function_uri = google_cloudfunctions2_function.url_add.service_config[0].uri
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

resource "google_api_gateway_gateway" "ingest" {
  provider   = google-beta
  gateway_id = "ingest"
  region     = var.region
  api_config = google_api_gateway_api_config.ingest.id
}

output "url_add_endpoint" {
  value = "https://${google_api_gateway_gateway.ingest.default_hostname}/url_add"
}
