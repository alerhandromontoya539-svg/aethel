from __future__ import annotations

import time
import re
from contextlib import contextmanager
from typing import Iterator


class LocalTelemetry:
    """Small in-memory metrics collector; it does not export spans or prompt contents."""

    def __init__(self) -> None:
        self.counters: dict[str, int] = {}
        self.timings: dict[str, list[float]] = {}

    @contextmanager
    def measure(self, name: str) -> Iterator[None]:
        started = time.perf_counter()
        try:
            yield
        finally:
            self.timings.setdefault(name, []).append(time.perf_counter() - started)

    def increment(self, name: str) -> None:
        self.counters[name] = self.counters.get(name, 0) + 1

    def snapshot(self) -> dict:
        return {
            "counters": dict(self.counters),
            "timings_seconds": {
                name: list(values) for name, values in self.timings.items()
            },
            "exporter": "in-memory",
        }


class OpenTelemetryLocal:
    """Optional OpenTelemetry metrics with an in-memory reader and no network exporter."""

    def __init__(self) -> None:
        try:
            from opentelemetry.sdk.metrics import MeterProvider
            from opentelemetry.sdk.metrics.export import InMemoryMetricReader
        except ImportError as exc:
            raise RuntimeError("Install the optional telemetry extra to enable OpenTelemetry.") from exc
        self.reader = InMemoryMetricReader()
        self.provider = MeterProvider(metric_readers=[self.reader])
        self.meter = self.provider.get_meter("aethel.local", "0.1.0")
        self._counters = {}
        self._histograms = {}

    @staticmethod
    def _name(name: str) -> str:
        value = name.replace(" ", "_")
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,62}", value):
            raise ValueError("metric name must be 1-63 safe characters and start with a letter")
        return value

    def increment(self, name: str, amount: int = 1) -> None:
        metric_name = self._name(name)
        if metric_name not in self._counters:
            self._counters[metric_name] = self.meter.create_counter(metric_name, unit="1")
        instrument = self._counters[metric_name]
        instrument.add(amount)

    @contextmanager
    def measure(self, name: str) -> Iterator[None]:
        started = time.perf_counter()
        try:
            yield
        finally:
            metric_name = self._name(name) + ".duration"
            if metric_name not in self._histograms:
                self._histograms[metric_name] = self.meter.create_histogram(metric_name, unit="s")
            instrument = self._histograms[metric_name]
            instrument.record(time.perf_counter() - started)

    def snapshot(self) -> dict:
        metrics = []
        data = self.reader.get_metrics_data()
        if data is not None:
            for resource_metrics in data.resource_metrics:
                for scope_metrics in resource_metrics.scope_metrics:
                    for metric in scope_metrics.metrics:
                        points = []
                        for point in metric.data.data_points:
                            point_data = {"attributes": dict(point.attributes)}
                            if hasattr(point, "value"):
                                point_data["value"] = point.value
                            if hasattr(point, "count"):
                                point_data["count"] = point.count
                            if hasattr(point, "sum"):
                                point_data["sum"] = point.sum
                            points.append(point_data)
                        metrics.append({"name": metric.name, "points": points})
        return {"metrics": metrics, "exporter": "in-memory"}

    def shutdown(self) -> None:
        self.provider.shutdown()
