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

## Drift checks from the repository root

- `make tf-plan` previews changes without saving or applying a plan.
- `make tf-drift-check` prints CLEAN, DRIFT or CHECK FAILED. A nonzero
  Make result calls for review. For automation that needs distinct exit
  codes, run `python3 -m scripts.tf_drift check` directly. Terraform uses
  0 for clean, 2 for changes and 1 for an error. Make can return 2 for
  either kind of unsuccessful recipe.
- `make tf-drift-drill` requires a clean plan and healthy staging at 256 MiB.
  It raises the limit to 384 MiB and applies only a saved, memory-only
  update to the original staging container. It checks the ID, start time,
  health and final plan. If the repair fails it attempts to undo the injected
  limit directly. The monitor skips a running drill to avoid test alerts.

A plan compares the current checkout with Docker. A local configuration
edit can trigger the same alert as a manual Docker change. Review the
plan and Git diff before deciding which to keep.

## Ubuntu user timer

Run from the repository root at ~/projects/cloudops with Terraform in
~/.local/bin, a working provider, and the existing private CloudOps Telegram
files. The timer runs while the Ubuntu user manager is active. It reads
the current checkout, so keep the scripts and Terraform directory available.

```bash
mkdir -p ~/.config/systemd/user
install -m 644 deploy/systemd/cloudops-drift.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now cloudops-drift.timer
systemctl --user list-timers cloudops-drift.timer
journalctl --user -u cloudops-drift.service -n 15 --no-pager
```

The first check runs after 15 seconds. Subsequent checks run five minutes
after completion. The service only plans. It sends a Telegram message on
drift, check failure or return to clean. It stores the last acknowledged
status under .cloudops-history and retries unacknowledged alerts on the
next check if the condition persists. Start a check immediately with
`systemctl --user start cloudops-drift.service`. Disable scheduled checks
with `systemctl --user disable --now cloudops-drift.timer`.

## Terraform checks in GitHub Actions

The Terraform job runs alongside Python checks. Both must pass before
the Docker build can run. From a clean checkout in this directory:

```bash
terraform fmt -check -diff -recursive
terraform init -backend=false -input=false -lockfile=readonly
terraform validate -no-color
terraform test -no-color
```

Before initialization, CI runs the pinned Trivy container against the
configuration with a read-only mount and networking disabled. It uses
embedded checks and fails on HIGH or CRITICAL findings. Update the pinned
scanner to refresh those checks.

Trivy alone missed privileged mode and a writable root filesystem in a
local Docker test case. The mock Docker tests enforce these settings,
the non-root user, dropped capabilities, isolation and digest validation.
The tests use plan mode. CI does not need the Ubuntu Docker socket,
Telegram credentials or local state. The Ubuntu timer checks live drift.
