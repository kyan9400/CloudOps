# CloudOps

## Overview

CloudOps is a personal DevOps engineering project focused on automating
application deployment, infrastructure management, monitoring and
failure recovery.

The project will run in a local Linux environment and progressively
introduce practices used in production infrastructure.

## Problem

Manual deployments can introduce configuration errors, inconsistent
environments and unnecessary downtime. Without proper monitoring,
identifying and resolving application failures becomes difficult.

CloudOps aims to address these challenges through automation,
reproducible infrastructure and observability.

## Goals

- Automate application testing and deployment.
- Build reproducible containerized environments.
- Manage infrastructure using code.
- Monitor application health and resource consumption.
- Implement automated failure recovery and deployment rollbacks.
- Practice troubleshooting through simulated incidents.
- Document engineering decisions and operational procedures.

## Planned Technology Stack

| Technology | Purpose |
|------------|---------|
| Linux | Operating environment |
| Python | Application development and automation |
| FastAPI | Backend service |
| Docker | Containerization |
| GitHub Actions | Continuous integration and delivery |
| Kubernetes | Container orchestration |
| Terraform | Infrastructure as Code |
| Prometheus | Metrics collection |
| Grafana | Monitoring dashboards |

## Project Status

Early development. The initial focus is on establishing a reproducible
development environment and building a small application that can
serve as a foundation for deployment automation.

## Local warehouse monitoring demo

Run `docker compose up -d --build --wait` from the repository root.
The monitor submits a synthetic scan, checks the saved receipt and waits
30 seconds before repeating. Prometheus scrapes the monitor every 5 seconds.

- [Grafana warehouse dashboard](http://127.0.0.1:3000/d/cloudops/cloudops-warehouse) allows local anonymous viewing.
- [Prometheus targets](http://127.0.0.1:9090/targets) shows scrape status.
- [Incident history](http://127.0.0.1:18000/incidents) reads the monitor's SQLite volume.
- [Warehouse API](http://127.0.0.1:18001/docs) stores demo scans in memory.

For a local fault drill, run
`WAREHOUSE_SIMULATE_DATA_LOSS=1 docker compose up -d warehouse`.
After three consecutive failures, check the active incident at
`http://127.0.0.1:18000/incidents/active`. Restore normal operation with
`WAREHOUSE_SIMULATE_DATA_LOSS=0 docker compose up -d warehouse`.
The next verified scan closes the incident. Recreating the warehouse clears
its in-memory parcels. Use synthetic data only.

Run `docker compose down` to stop the stack and retain the named volumes.
