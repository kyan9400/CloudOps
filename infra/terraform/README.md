# CloudOps staging on local Docker

Terraform manages one internal bridge and one API container on the Ubuntu
lab engine at `unix:///run/cloudops-docker.sock`. Compose continues to own
the monitoring stack and blue-green deployment. The watcher does not
update staging. No host ports are published here.

## Reproduce the lab

Use Terraform 1.17.x in Ubuntu. From the repository root, select the lab
engine and enter this directory. The default digest in main.tf must be
available locally. If missing, pull that exact verified GHCR reference
with Docker first. Terraform reads the image without taking ownership.

```bash
source ~/.config/cloudops/docker.sh
cd infra/terraform
umask 077
terraform init -lockfile=readonly
terraform fmt -check
terraform validate
terraform plan -out=staging.tfplan
```

On first setup expect only docker_network.staging and docker_container.api
to be created. Review the plan before applying it. Skip apply when the
plan already shows no changes.

```bash
terraform apply staging.tfplan
terraform state list
docker exec cloudops-tf-staging-api python -c 'import urllib.request as u; print(u.urlopen("http://127.0.0.1:8000/health",timeout=3).read().decode())'
terraform plan -detailed-exitcode
```

Expect a healthy JSON response and a final exit code of 0. Exit code 2
means Terraform proposes changes. Exit code 1 means the command failed.

Keep terraform.tfstate on this machine. It maps Terraform addresses to
Docker resources. Commit .terraform.lock.hcl with the configuration.
Keep saved plans, state and local variable files out of Git.
