# Robot and sensor contract

## Current simulation only

`SimulationRobot` is an in-memory differential-drive safety model. It does not open a serial port, ROS graph, camera, motor controller, or robot. Startup is stopped; operator confirmation is explicit for reset; commands have linear/angular bounds and expiry; a watchdog latches a stop.

The Python boundary defines `CameraSource`, `DepthSource`, `ObjectDetector`, `ObjectTracker`, `PersonPerceiver`, `SpatialLocalizer`, `RobotTransport`, and `NavigationTransport`. Camera samples carry source/frame/time/color-space metadata; depth carries units/time; localization carries frame/time/confidence; navigation uses finite map-frame goals with explicit result/cancel calls. The current depth, person-perception, localization, and navigation defaults fail closed. `SimulationRobot` is the only implemented command transport.

## ROS 2 boundary

The reserved contract targets ROS 2 Jazzy and Nav2 message/action concepts:

- `/cmd_vel`: bounded velocity command
- `/odom`, `/tf`: localization state
- `/scan`, `/map`: simulated sensor/map state
- `/navigate_to_pose`: navigation goal action

No `rclpy` adapter, Gazebo/Ignition plugin, Webots bridge, Nav2 lifecycle node, or QoS configuration is implemented or tested. A future adapter must require simulator identification, check freshness and frame IDs, mediate commands through the safety layer, and default to stop on lost heartbeat.

Navigation goal validation and the absence of a configured navigation adapter are covered by tests; path planning and movement are not simulated.

## Perception contracts

OpenCV emits `motion.detected` events with frame index, changed-pixel count, size, confidence, and timestamp. It intentionally does not identify a person or recognize objects. Object/person detection interfaces fail closed until a separately licensed detector and consent policy are chosen. Sensor readings carry source, timestamp, unit, and confidence; stale readings can be marked and should never be treated as current.

## No physical validation

Simulation tests prove only Python state transitions and guard behavior. They do not prove collision avoidance, braking distance, network timing, EMC, motor driver behavior, battery cutoff, or physical emergency-stop wiring. Do not connect actuators through this build.
