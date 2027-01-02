resource "google_compute_instance" "vpn_relay" {
  name         = "lenie-vpn-relay"
  machine_type = "e2-micro"
  zone         = var.zone
  tags         = ["vpn-relay"]

  boot_disk {
    initialize_params {
      image = "debian-cloud/debian-12"
      size  = 10
      type  = "pd-standard"
    }
  }

  network_interface {
    network = "default"
    access_config {}
  }

  service_account {
    email  = google_service_account.vpn_relay_vm.email
    scopes = ["cloud-platform"]
  }

  # Stops the relay 6 h after every start, so it is not left on by accident. Set on the running
  # instance with `gcloud compute instances set-scheduling`; declared here so a recreated VM keeps it.
  scheduling {
    max_run_duration {
      seconds = 21600
    }
    instance_termination_action = "STOP"
  }

  metadata_startup_script = file("${path.module}/data/openvpn-install-startup.sh")
}
