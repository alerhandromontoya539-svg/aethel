from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol
from datetime import timedelta
import math


@dataclass(slots=True)
class SensorReading:
    sensor_id: str
    kind: str
    value: Any
    unit: str
    observed_at: str
    source: str
    confidence: float = 1.0


class SensorSource(Protocol):
    def read(self) -> SensorReading | None: ...


@dataclass(slots=True)
class WorldState:
    updated_at: str = ""
    robot_pose: dict[str, float] | None = None
    sensors: dict[str, SensorReading] = field(default_factory=dict)
    perception_events: list[dict[str, Any]] = field(default_factory=list)
    stale_sensors: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.updated_at:
            self.updated_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds")

    def update_sensor(self, reading: SensorReading) -> None:
        if not 0.0 <= reading.confidence <= 1.0:
            raise ValueError("sensor confidence must be between 0 and 1")
        self.sensors[reading.sensor_id] = reading
        self.updated_at = reading.observed_at
        self.stale_sensors = [sensor_id for sensor_id in self.stale_sensors if sensor_id != reading.sensor_id]

    def mark_stale(self, maximum_age_seconds: float = 5.0, now: datetime | None = None) -> list[str]:
        if maximum_age_seconds < 0:
            raise ValueError("maximum sensor age must be non-negative")
        current = now or datetime.now(timezone.utc)
        stale: list[str] = []
        for sensor_id, reading in self.sensors.items():
            try:
                observed = datetime.fromisoformat(reading.observed_at)
                if observed.tzinfo is None:
                    observed = observed.replace(tzinfo=timezone.utc)
                if current - observed > timedelta(seconds=maximum_age_seconds):
                    stale.append(sensor_id)
            except ValueError:
                stale.append(sensor_id)
        self.stale_sensors = sorted(stale)
        return list(self.stale_sensors)

    def update_pose(self, pose: dict[str, float], source: str) -> None:
        required = {"x", "y", "yaw"}
        if not required.issubset(pose):
            raise ValueError("pose must include x, y, and yaw")
        values = {key: float(pose[key]) for key in required}
        if not all(math.isfinite(value) for value in values.values()):
            raise ValueError("pose values must be finite")
        self.robot_pose = values
        self.updated_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        self.perception_events.append(
            {
                "event_type": "spatial.pose_updated",
                "source": source,
                "observed_at": self.updated_at,
                "pose": self.robot_pose,
            }
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "updated_at": self.updated_at,
            "robot_pose": self.robot_pose,
            "sensors": {key: asdict(value) for key, value in self.sensors.items()},
            "perception_events": self.perception_events[-100:],
            "stale_sensors": self.stale_sensors,
        }
