mock_provider "docker" {}

run "staging_security" {
  command = plan

  assert {
    condition     = docker_container.api.read_only == true && docker_container.api.privileged != true
    error_message = "Staging requires a read-only filesystem and unprivileged mode."
  }

  assert {
    condition     = docker_container.api.user == "10001:10001" && contains(docker_container.api.security_opts, "no-new-privileges:true")
    error_message = "Keep the staging API non-root and block privilege escalation."
  }

  assert {
    condition = alltrue([
      for c in docker_container.api.capabilities : contains(c.drop, "ALL") && length(coalesce(c.add, toset([]))) == 0
    ]) && length(docker_container.api.capabilities) == 1
    error_message = "Drop all Linux capabilities without adding any back."
  }

  assert {
    condition = (
      docker_network.staging.internal &&
      docker_container.api.network_mode == docker_network.staging.name &&
      length(coalesce(docker_container.api.ports, [])) == 0 &&
      docker_container.api.publish_all_ports != true
    )
    error_message = "Keep staging on its internal network without published ports."
  }
}

run "reject_mutable_tag" {
  command = plan
  variables {
    api_image = "ghcr.io/kyan9400/cloudops:latest"
  }
  expect_failures = [var.api_image]
}
