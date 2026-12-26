"""Process-local metrics for one monitored warehouse."""

from prometheus_client import CollectorRegistry, Counter, Gauge, Histogram

from app.synthetic import TransactionResult


class MonitorMetrics:
    def __init__(self):
        self.registry = CollectorRegistry()
        self.transactions = Counter(
            "cloudops_transactions_total",
            "Completed warehouse checks",
            ["result"],
            registry=self.registry,
        )
        for label in ("success", "failure"):
            self.transactions.labels(label)
        self.duration = Histogram(
            "cloudops_transaction_duration_seconds",
            "Time to submit and verify a scan",
            registry=self.registry,
        )
        self.active = Gauge(
            "cloudops_incident_active",
            "One while an incident is open",
            registry=self.registry,
        )
        self.success = Gauge(
            "cloudops_last_transaction_success",
            "One if the last scan was verified",
            registry=self.registry,
        )
        self.success.set(float("nan"))
        self.recovery = Histogram(
            "cloudops_recovery_duration_seconds",
            "Detection to verified recovery",
            buckets=(1, 5, 15, 30, 60, 120, 300, 900, 3600),
            registry=self.registry,
        )

    def observe(self, result: TransactionResult, active: bool, recovery: float | None):
        self.transactions.labels("success" if result.healthy else "failure").inc()
        self.duration.observe(result.duration_ms / 1000)
        self.active.set(int(active))
        self.success.set(int(result.healthy))
        if recovery is not None:
            self.recovery.observe(recovery)
