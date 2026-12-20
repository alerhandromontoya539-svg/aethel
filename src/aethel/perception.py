from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Iterable, Protocol
from uuid import uuid4


@dataclass(slots=True)
class PerceptionEvent:
    event_id: str
    event_type: str
    source: str
    observed_at: str
    confidence: float
    payload: dict[str, Any]
    consent_scope: str = "synthetic_or_non_personal"


class FrameProcessor(Protocol):
    def process(self, frame: Any, frame_index: int = 0) -> list[PerceptionEvent]: ...


@dataclass(slots=True)
class CameraFrame:
    """Hardware-neutral camera sample; implementations must supply capture time and frame id."""

    frame: Any
    source_id: str
    frame_index: int
    captured_at: str
    color_space: str


class CameraSource(Protocol):
    def read_frame(self) -> CameraFrame | None: ...
    def close(self) -> None: ...


@dataclass(slots=True)
class DepthFrame:
    data: Any
    source_id: str
    observed_at: str
    unit: str = "m"


class DepthSource(Protocol):
    def read_depth(self) -> DepthFrame | None: ...


@dataclass(slots=True)
class ObjectTrack:
    track_id: str
    class_name: str
    confidence: float
    first_seen_at: str
    last_seen_at: str
    source_id: str
    bounding_box_xyxy: tuple[int, int, int, int]


class ObjectTracker(Protocol):
    def update(self, detections: list[PerceptionEvent]) -> list[ObjectTrack]: ...


@dataclass(slots=True)
class PoseEstimate:
    x: float
    y: float
    yaw: float
    frame_id: str
    observed_at: str
    source_id: str
    confidence: float


class SpatialLocalizer(Protocol):
    def estimate_pose(self) -> PoseEstimate | None: ...


class MotionProcessor:
    """Optional OpenCV motion detector; does not identify people or objects."""

    def __init__(self, minimum_changed_pixels: int = 200) -> None:
        try:
            import cv2
        except ImportError as exc:
            raise RuntimeError(
                "Install the optional vision extra to use OpenCV motion detection."
            ) from exc
        self.cv2 = cv2
        self.minimum_changed_pixels = max(1, minimum_changed_pixels)
        self._previous: Any | None = None

    def process(self, frame: Any, frame_index: int = 0) -> list[PerceptionEvent]:
        if frame is None or getattr(frame, "size", 0) == 0:
            raise ValueError("frame is empty")
        cv2 = self.cv2
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        if self._previous is None:
            self._previous = gray
            return []
        if gray.shape != self._previous.shape:
            self._previous = gray
            raise ValueError("frame dimensions changed within the stream")
        difference = cv2.absdiff(self._previous, gray)
        self._previous = gray
        _, threshold = cv2.threshold(difference, 25, 255, cv2.THRESH_BINARY)
        changed_pixels = int(cv2.countNonZero(threshold))
        if changed_pixels < self.minimum_changed_pixels:
            return []
        return [
            PerceptionEvent(
                event_id=str(uuid4()),
                event_type="motion.detected",
                source="opencv.motion",
                observed_at=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
                confidence=min(1.0, changed_pixels / max(1, gray.size)),
                payload={
                    "frame_index": frame_index,
                    "changed_pixels": changed_pixels,
                    "frame_width": int(gray.shape[1]),
                    "frame_height": int(gray.shape[0]),
                },
            )
        ]


class ObjectDetector(Protocol):
    def detect(self, frame: Any, *, consent_confirmed: bool) -> list[PerceptionEvent]: ...


class PersonPerceiver(Protocol):
    def detect_people(
        self,
        frame: Any,
        *,
        consent_confirmed: bool,
        purpose: str,
    ) -> list[PerceptionEvent]: ...


class UnconfiguredObjectDetector:
    def detect(self, frame: Any, *, consent_confirmed: bool) -> list[PerceptionEvent]:
        del frame, consent_confirmed
        raise RuntimeError(
            "No object-detection model is configured. Detection and person perception "
            "are disabled until a licensed model and consent policy are configured."
        )


class HighContrastBlobDetector:
    """Finds generic high-contrast image regions; it does not classify objects."""

    def __init__(
        self,
        minimum_area: int = 200,
        threshold: int = 32,
        maximum_objects: int = 20,
    ) -> None:
        try:
            import cv2
        except ImportError as exc:
            raise RuntimeError("Install the optional vision extra to use OpenCV detection.") from exc
        if minimum_area < 1 or not 1 <= threshold <= 254 or not 1 <= maximum_objects <= 100:
            raise ValueError("invalid high-contrast detector bounds")
        self.cv2 = cv2
        self.minimum_area = minimum_area
        self.threshold = threshold
        self.maximum_objects = maximum_objects

    def detect(
        self,
        frame: Any,
        *,
        consent_confirmed: bool,
    ) -> list[PerceptionEvent]:
        if not consent_confirmed:
            raise PermissionError("local object-event analysis requires explicit consent confirmation")
        if frame is None or getattr(frame, "size", 0) == 0:
            raise ValueError("frame is empty")
        if len(getattr(frame, "shape", ())) not in (2, 3):
            raise ValueError("frame must be a grayscale or color image array")
        height, width = int(frame.shape[0]), int(frame.shape[1])
        if height < 1 or width < 1 or height > 4096 or width > 4096 or height * width > 16_000_000:
            raise ValueError("frame exceeds the 16-megapixel detector limit")
        if getattr(frame, "dtype", None) is None or frame.dtype.name != "uint8":
            raise ValueError("frame must use 8-bit unsigned pixel values")
        if len(frame.shape) == 2:
            gray = frame
        elif frame.shape[2] == 3:
            gray = self.cv2.cvtColor(frame, self.cv2.COLOR_BGR2GRAY)
        elif frame.shape[2] == 4:
            gray = self.cv2.cvtColor(frame, self.cv2.COLOR_BGRA2GRAY)
        else:
            raise ValueError("color frame must have three or four channels")
        _, mask = self.cv2.threshold(gray, self.threshold, 255, self.cv2.THRESH_BINARY)
        contours, _ = self.cv2.findContours(
            mask, self.cv2.RETR_EXTERNAL, self.cv2.CHAIN_APPROX_SIMPLE
        )
        candidates: list[tuple[float, tuple[int, int, int, int]]] = []
        for contour in contours:
            area = float(self.cv2.contourArea(contour))
            if area < self.minimum_area:
                continue
            x, y, box_width, box_height = self.cv2.boundingRect(contour)
            box_area = max(1, int(box_width) * int(box_height))
            confidence = min(0.95, area / box_area)
            candidates.append((confidence, (int(x), int(y), int(x + box_width), int(y + box_height))))
        candidates.sort(key=lambda item: (item[1][2] - item[1][0]) * (item[1][3] - item[1][1]), reverse=True)
        now = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
        return [
            PerceptionEvent(
                event_id=str(uuid4()),
                event_type="object.candidate_detected",
                source="opencv.high_contrast_blob",
                observed_at=now,
                confidence=confidence,
                payload={
                    "frame_width": width,
                    "frame_height": height,
                    "bounding_box_xyxy": list(bbox),
                    "class_name": "unclassified_high_contrast_region",
                    "classification": "generic_blob_only",
                },
            )
            for confidence, bbox in candidates[: self.maximum_objects]
        ]


class LocalObjectAndMotionProcessor:
    """Combines generic local image regions with frame-to-frame motion events."""

    def __init__(
        self,
        minimum_area: int = 200,
        minimum_changed_pixels: int = 200,
    ) -> None:
        self.objects = HighContrastBlobDetector(minimum_area=minimum_area)
        self.motion = MotionProcessor(minimum_changed_pixels=minimum_changed_pixels)

    def process(self, frame: Any, frame_index: int = 0) -> list[PerceptionEvent]:
        events = self.objects.detect(frame, consent_confirmed=True)
        events.extend(self.motion.process(frame, frame_index))
        for event in events:
            event.payload["frame_index"] = frame_index
        return events


class UnconfiguredPersonPerceiver:
    def detect_people(
        self,
        frame: Any,
        *,
        consent_confirmed: bool,
        purpose: str,
    ) -> list[PerceptionEvent]:
        del frame, consent_confirmed, purpose
        raise RuntimeError(
            "Person perception is disabled until a licensed model, explicit consent, "
            "and a narrowly defined purpose are configured."
        )


class UnconfiguredDepthSource:
    def read_depth(self) -> DepthFrame | None:
        raise RuntimeError("No depth sensor adapter is configured.")


class UnconfiguredSpatialLocalizer:
    def estimate_pose(self) -> PoseEstimate | None:
        raise RuntimeError("No spatial localization adapter is configured.")


def process_frames(
    processor: FrameProcessor,
    frames: Iterable[Any],
) -> list[PerceptionEvent]:
    events: list[PerceptionEvent] = []
    for index, frame in enumerate(frames):
        events.extend(processor.process(frame, index))
    return events


def process_video_file(
    video_path: str,
    processor: FrameProcessor,
    max_frames: int = 300,
) -> list[PerceptionEvent]:
    """Process a bounded local video file; camera indexes and remote streams are not accepted."""
    from pathlib import Path

    path = Path(video_path)
    if not path.is_file():
        raise FileNotFoundError("local video file was not found")
    if not 1 <= max_frames <= 10_000:
        raise ValueError("max_frames must be between 1 and 10,000")
    try:
        import cv2
    except ImportError as exc:
        raise RuntimeError("Install the optional vision extra to process video.") from exc
    capture = cv2.VideoCapture(str(path))
    if not capture.isOpened():
        capture.release()
        raise ValueError("video could not be opened by the local decoder")
    reported_count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if reported_count > max_frames:
        capture.release()
        raise ValueError("video exceeds the configured frame limit")
    events: list[PerceptionEvent] = []
    try:
        for index in range(max_frames):
            success, frame = capture.read()
            if not success:
                break
            events.extend(processor.process(frame, index))
        else:
            success, _ = capture.read()
            if success:
                raise ValueError("video exceeds the configured frame limit")
    finally:
        capture.release()
    return events


def event_as_dict(event: PerceptionEvent) -> dict[str, Any]:
    return asdict(event)
