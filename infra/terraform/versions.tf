terraform {
  required_version = "~> 1.17.0"

  required_providers {
    docker = {
      source  = "kreuzwerker/docker"
      version = "4.7.0"
    }
  }
}

provider "docker" {
  host = "unix:///run/cloudops-docker.sock"
}
