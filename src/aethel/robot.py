from __future__ import annotations

import threading
import time
import math
from dataclasses import asdict, dataclass
from typing import Protocol


@dataclass(slots=True)
class VelocityCommand:
    linear_x: float
    angular_z: float
    issued_monotonic: float
    valid_for_seconds: float = 0.5


@dataclass(slots=True)
class RobotState:
    mode: str = "simulation"
    connected: bool = True
    emergency_stop: bool = True
    motion_enabled: bool = False
    linear_x: float = 0.0
    angular_z: float = 0.0
    last_command_monotonic: float = 0.0
    valid_for_seconds: float = 0.5
    safety_reason: str = "startup stop is latched"


class RobotTransport(Protocol):
    def state(self) -> RobotState: ...
    def command_velocity(self, linear_x: float, angular_z: float, valid_for_seconds: float = 0.5) -> RobotState: ...
    def emergency_stop(self, reason: str) -> RobotState: ...


@dataclass(slots=True)
class NavigationGoal:
    x: float
    y: float
    yaw: float
    frame_id: str = "map"

    def __post_init__(self) -> None:
        if not all(math.isfinite(value) for value in (self.x, self.y, self.yaw)):
            raise ValueError("navigation coordinates must be finite")
        if not self.frame_id.strip():
            raise ValueError("navigation frame_id is required")


@dataclass(slots=True)
class NavigationResult:
    goal_id: str
    status: str
    detail: str = ""


class NavigationTransport(Protocol):
    """Adapter boundary for a simulator navigation action such as Nav2 NavigateToPose."""

    def send_goal(self, goal: NavigationGoal) -> str: ...
    def get_result(self, goal_id: str) -> NavigationResult: ...
    def cancel_goal(self, goal_id: str) -> NavigationResult: ...


class UnconfiguredNavigationTransport:
    def send_goal(self, goal: NavigationGoal) -> str:
        del goal
        raise RuntimeError("No navigation transport is configured; no goal was sent.")

    def get_result(self, goal_id: str) -> NavigationResult:
        del goal_id
        raise RuntimeError("No navigation transport is configured.")

    def cancel_goal(self, goal_id: str) -> NavigationResult:
        del goal_id
        raise RuntimeError("No navigation transport is configured.")


class SimulationRobot:
    """In-memory differential-drive simulation; no physical transport exists here."""

    def __init__(
        self,
        max_linear: float = 0.25,
        max_angular: float = 0.7,
        watchdog_seconds: float = 0.5,
    ) -> None:
        self.max_linear = abs(max_linear)
        self.max_angular = abs(max_angular)
        self.watchdog_seconds = max(0.1, watchdog_seconds)
        self._lock = threading.RLock()
        self._state = RobotState()

    def state(self) -> RobotState:
        with self._lock:
            self._watchdog_locked()
            return RobotState(**asdict(self._state))

    def enable_motion(self, simulation_confirmed: bool) -> RobotState:
        if not simulation_confirmed:
            raise PermissionError("motion can only be enabled after simulation is explicitly confirmed")
        with self._lock:
            self._state.emergency_stop = False
            self._state.motion_enabled = True
            self._state.last_command_monotonic = 0.0
            self._state.safety_reason = ""
            return self.state()

    def command_velocity(
        self,
        linear_x: float,
        angular_z: float,
        valid_for_seconds: float = 0.5,
    ) -> RobotState:
        with self._lock:
            self._watchdog_locked()
            if self._state.emergency_stop or not self._state.motion_enabled:
                raise PermissionError("robot motion is stopped")
            if not math.isfinite(linear_x) or not math.isfinite(angular_z):
                raise ValueError("velocity values must be finite numbers")
            if not 0.05 <= valid_for_seconds <= 1.0:
                raise ValueError("command expiry must be between 0.05 and 1.0 seconds")
            if abs(linear_x) > self.max_linear or abs(angular_z) > self.max_angular:
                raise ValueError("requested velocity exceeds simulation safety limits")
            now = time.monotonic()
            self._state.linear_x = float(linear_x)
            self._state.angular_z = float(angular_z)
            self._state.last_command_monotonic = now
            self._state.valid_for_seconds = valid_for_seconds
            return self.state()

    def emergency_stop(self, reason: str) -> RobotState:
        with self._lock:
            self._state.emergency_stop = True
            self._state.motion_enabled = False
            self._state.linear_x = 0.0
            self._state.angular_z = 0.0
            self._state.safety_reason = reason[:300] or "emergency stop requested"
            return self.state()

    def reset_stop(self, simulation_confirmed: bool, operator_confirmed: bool) -> RobotState:
        if not simulation_confirmed or not operator_confirmed:
            raise PermissionError("stop reset requires operator confirmation in simulation")
        with self._lock:
            self._state.emergency_stop = False
            self._state.motion_enabled = True
            self._state.last_command_monotonic = 0.0
            self._state.safety_reason = ""
            return self.state()

    def _watchdog_locked(self) -> None:
        if (
            self._state.motion_enabled
            and self._state.last_command_monotonic > 0
            and time.monotonic() - self._state.last_command_monotonic
            > min(self.watchdog_seconds, self._state.valid_for_seconds)
        ):
            self._state.emergency_stop = True
            self._state.motion_enabled = False
            self._state.linear_x = 0.0
            self._state.angular_z = 0.0
            self._state.safety_reason = "command watchdog expired"


ROS2_CONTRACT = {
    "distribution": "Jazzy",
    "simulation_only": True,
    "topics": {
        "velocity_command": "/cmd_vel",
        "odometry": "/odom",
        "laser_scan": "/scan",
        "transform_tree": "/tf",
        "map": "/map",
    },
    "actions": {"navigation_goal": "/navigate_to_pose"},
    "required_safety": [
        "simulator-confirmed transport",
        "command expiry and watchdog",
        "latched stop",
        "velocity limits",
        "no direct LLM-to-actuator route",
    ],
}
