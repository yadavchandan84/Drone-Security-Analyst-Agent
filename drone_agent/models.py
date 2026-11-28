"""Core data types shared by every stage of the pipeline."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional


class Severity(str, Enum):
    INFO = "INFO"
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"

    @property
    def rank(self) -> int:
        return _SEVERITY_ORDER.index(self)

    def escalate(self) -> "Severity":
        return _SEVERITY_ORDER[min(self.rank + 1, len(_SEVERITY_ORDER) - 1)]

    @classmethod
    def parse(cls, value: "str | Severity") -> "Severity":
        return value if isinstance(value, Severity) else cls(str(value).upper())


_SEVERITY_ORDER = [Severity.INFO, Severity.LOW, Severity.MEDIUM, Severity.HIGH, Severity.CRITICAL]


@dataclass(frozen=True)
class Telemetry:
    """One telemetry sample from the drone."""

    timestamp: datetime
    zone: str
    lat: float
    lon: float
    altitude_m: float
    battery_pct: float
    heading_deg: float = 0.0
    drone_id: str = "dock-drone-01"


@dataclass
class Frame:
    """One video frame. In simulation the VLM output is supplied as `description`."""

    frame_id: int
    timestamp: datetime
    description: str = ""
    image_path: Optional[str] = None
    source: str = "simulated"


@dataclass
class Detection:
    """A single object/activity extracted from a frame description."""

    object_type: str                  # vehicle | person | animal | package | hazard
    subtype: Optional[str] = None     # truck, car, suv, fox, fire ...
    color: Optional[str] = None
    make: Optional[str] = None
    model: Optional[str] = None
    action: Optional[str] = None      # entering, exiting, loitering, climbing ...
    clothing: Optional[str] = None
    count: int = 1
    suspicious: list[str] = field(default_factory=list)
    confidence: float = 0.9
    entity_key: str = ""
    label: str = ""


@dataclass
class Observation:
    """A frame fused with the telemetry that was current when it was captured."""

    frame: Frame
    telemetry: Optional[Telemetry]
    zone: str
    detections: list[Detection] = field(default_factory=list)


@dataclass
class Alert:
    rule_ids: list[str]
    severity: Severity
    message: str
    timestamp: datetime
    zone: str
    recommendation: str = ""
    reasons: list[str] = field(default_factory=list)
    frame_id: Optional[int] = None
    entity_key: Optional[str] = None

    def __str__(self) -> str:
        return f"ALERT [{self.severity.value}] {self.message}"
