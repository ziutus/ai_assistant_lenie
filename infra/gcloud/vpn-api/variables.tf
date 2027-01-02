variable "project_id" {
  type = string
}

variable "region" {
  description = "Region of the gateway"
  type        = string
  default     = "europe-west1"
}

variable "function_region" {
  description = "Region of the control function (../terraform)"
  type        = string
  default     = "europe-central2"
}

variable "function_name" {
  type    = string
  default = "vpn-relay-control"
}
