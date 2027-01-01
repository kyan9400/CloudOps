# A three-minute CloudOps demo

[Project overview](../README.md) · [Architecture diagram](architecture.svg) · [Operations guide](operations.md)

## Explain it in one sentence

> I built a warehouse demo where a scanner says a parcel was saved even when it disappeared. CloudOps catches that problem, and I also built a way to test software updates gradually and roll them back when they slow the service down.

## Before the meeting

From the repository root in Ubuntu, run `make install` to prepare the locked Python environment. Run `make check` to check formatting, lint, and tests. Run `make demo` once to rehearse. Open [the diagram](architecture.svg) beside your terminal. You can leave Docker and Kubernetes out of the live presentation.

## 0:00–0:45 · The missing parcel

Ask the audience, “If the scanner said success, how would you prove the parcel is in the system?”

Run the following command. It calls the actual warehouse and incident API handlers in memory. It uses a new database for this run, sends no alerts, and leaves your running services alone.

```bash
make demo
```

Point to the first row. The health request returns 200, the scan returns 201, and the lookup returns 200. The monitor also checks that the returned receipt matches the one it submitted.

## 0:45–1:30 · The evidence

Point to rows two through four. The warehouse deliberately skips saving the parcel. The first two columns still look successful. Only the lookup changes to 404.

> The first two misses are warnings. On the third, the monitor opens one incident in SQLite. Then the demo removes the fault. A fresh scan comes back with a matching receipt, and the same incident closes.

Show `0 active`. The demo queries the incident API to confirm closure, then deletes the temporary database. Recovery proves the next transaction works. It does not recreate the missing parcels.

## 1:30–2:15 · The release decision

Point to the middle row of the diagram. Explain how the same idea of checking the result applies to deployments.

> GitHub Actions tests the code and scans the image. After a successful main build, my local agent checks the published image and starts it beside the current version. Nginx sends a small share of requests to it. I compare speed before sending more traffic.

The colors blue and green are interchangeable slots. A digest identifies the exact image. A canary is the new version receiving a limited share of traffic. The release test probes the CloudOps health endpoint. The parcel check is a separate monitor.

## 2:15–3:00 · The rollback

Show the [recorded drill](#rollback-evidence). If the monitoring stack is already running, open [Grafana](http://127.0.0.1:3000/d/cloudops-deployments/cloudops-deployments) and scroll to **Latest isolated rollback drill**. Check the recorded time because later drills replace the displayed sample.

> The new version was still answering, but it was much slower. I held the target at 10% and repeated the test. It failed again, so the controller restored the original version. I checked its speed twice before calling it recovered.

Finish by explaining the earlier [missed slowdown](#what-the-first-drill-missed). That is the key engineering tradeoff.

## Release evidence

The [main workflow](https://github.com/kyan9400/CloudOps/actions/runs/53161898780) published the image for [`1c51436`](https://github.com/kyan9400/CloudOps/commit/1c51436bbb8a4b8aecad89618e7650161953fedc). The following measurements came from the local Docker agent. GitHub ran the build and publication jobs. The laptop ran the traffic test.

| Target to blue | Observed | Blue p95 | Green p95 in same window |
|---|---:|---:|---:|
| Baseline | 0% | — | 184.4 ms |
| 10% | 8.67% | 41.7 ms | 37.8 ms |
| 25% | 23.78% | 12.2 ms | 15.2 ms |
| 50% | 48.89% | 10.0 ms | 9.6 ms |
| 100% | 100% | 8.8 ms | — |

Each window scheduled 15 requests per second for 30 seconds. All 2,250 requests succeeded across five windows, with no skips. The agent recorded 193.1 seconds including rollout overhead. Kind was temporarily stopped for this deployment. The slow initial baseline and changing laptop load prevent a reliable speedup claim.

## Rollback evidence

In a **separate isolated Docker drill**, the same application image ran in both slots. Middleware delayed blue's health response by 550 ms. No customer traffic was involved.

| Window | Measured p95 | Decision |
|---|---:|---|
| Green baseline | 22.2 ms | Record reference |
| Blue at 10% | 562.6 ms | Hold and retry |
| Blue at 10% again | 566.4 ms | Restore green |
| Green after rollback | 16.8 ms | First pass |
| Green again | 13.4 ms | Recovery verified |

Green measured 15.4 and 14.7 ms alongside the two slow blue windows. That concurrent comparison supports the candidate diagnosis. To reproduce the scenario after setup, follow the [drill prerequisites](operations.md#test-promotion-and-rollback) and run `make perf-rollback-drill`. Expect different numbers.

## What the first drill missed

A separate 120 ms delay test started with a 363 ms p95 baseline. Blue measured 289 ms against green's 174 ms in the 10% window. The baseline rule let it advance. A drill safeguard restored green after the 100% stage. That run **failed** its early-rollback requirement.

CloudOps now warns when a candidate passes the baseline but is materially slower than the simultaneous original. The warning is advisory. A potential improvement is to reject an unstable baseline before beginning a rollout.

## Questions to practice

**What is p95?** Sort the response times. Roughly 95 out of 100 requests were at or below this value. An average can hide slow requests.

**Why wait for three missing parcels?** It reduces false alarms from occasional failures but delays detection. In the normal worker, each check finishes before the next 30-second wait starts. The demo removes those waits.

**Why retry a slow release?** A busy host can cause a temporary spike. A qualifying latency or throughput regression gets a second measurement after five seconds. If it passes, a third check follows ten seconds later. Two consecutive passes are required after the first failure. A bad HTTP response or invalid measurement aborts the rollout immediately.

**What counts as slow?** Candidate p95 must increase by both 25% and 5 ms to fail the latency rule. A drop of more than 10% in overall successful requests per second also fails the comparison.

**How do you separate app problems from host overload?** Compare the two versions during the same window and check how much time Linux tasks spent waiting for CPU or memory. These signals support a hypothesis. They cannot prove a root cause.

**What did you personally do?** Describe one decision you can defend, one command you can run, and one result you verified. Be clear about where you used AI assistance. For example, explain why you chose to check the saved receipt and how you tested a false success.
