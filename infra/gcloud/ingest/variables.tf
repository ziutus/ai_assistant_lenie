variable "project_id" {
  description = "Your GCP project, passed with --input-values=project_id=..."
  type        = string
}

variable "region" {
  type    = string
  default = "europe-west1"
}

variable "content_retention_days" {
  type    = number
  default = 90
}
