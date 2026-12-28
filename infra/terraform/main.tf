variable "api_image" {
  description = "Verified CloudOps image already present in the local Docker engine."
  type        = string
  default     = "ghcr.io/kyan9400/cloudops@sha256:e6d861099caf3438bc3d4d7003fc088a7b5dde673991523e7edb52140bcfbafa"

  validation {
    condition     = can(regex("^ghcr[.]io/kyan9400/cloudops@sha256:[0-9a-f]{64}$", var.api_image))
    error_message = "Use a CloudOps GHCR image pinned by SHA-256 digest."
  }
}

data "docker_image" "api" {
  name = var.api_image
}

resource "docker_network" "staging" {
  name     = "cloudops-tf-staging"
  driver   = "bridge"
  internal = true
}

resource "docker_container" "api" {
  name          = "cloudops-tf-staging-api"
  image         = data.docker_image.api.id
  user          = "10001:10001"
  read_only     = true
  memory        = 256
  memory_swap   = 512
  cpus          = "1"
  security_opts = ["no-new-privileges:true"]
  wait          = true
  wait_timeout  = 360

  healthcheck {
    test         = ["CMD", "python", "-S", "-c", "from urllib.request import urlopen; r = urlopen('http://127.0.0.1:8000/health', timeout=2); import sys; sys.exit(0 if r.status == 200 else 1)"]
    interval     = "30s"
    timeout      = "15s"
    start_period = "5s"
    retries      = 3
  }

  capabilities {
    drop = ["ALL"]
  }

  network_mode = docker_network.staging.name
}
