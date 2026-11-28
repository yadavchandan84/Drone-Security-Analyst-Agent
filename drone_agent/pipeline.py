"""Streaming pipeline: ingest -> fuse -> describe -> detect -> track -> alert -> index.

Telemetry and frames arrive as one time-ordered stream. Each frame is fused
with the latest telemetry sample (which tells us where the drone, and so the
camera, was), described (VLM or simulated text), parsed into detections,
matched against the running security context, checked against the rules and
written to the index. Everything is incremental, so the same code serves a
live feed and a recorded one.
"""
from __future__ import annotations

import re
import time as _time
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Callable, Iterable, Optional

from .config import AgentConfig
from .context import SecurityContext
from .indexing import FrameIndex
from .models import Alert, Frame, Observation, Telemetry
from .perception.detector import detect
from .perception.vlm import FrameDescriber, SimulatedDescriber
from .rules import RuleEngine
from .simulator import FeedItem

STALE_TELEMETRY = timedelta(minutes=5)


@dataclass
class FrameResult:
    observation: Observation
    logs: list[str] = field(default_factory=list)
    alerts: list[Alert] = field(default_factory=list)


def format_log(label: str, zone: str, ts, action: Optional[str], confidence: float) -> str:
    extra = []
    if action:
        extra.append(action)
    if confidence < 0.6:
        extra.append("low confidence")
    suffix = f" ({', '.join(extra)})" if extra else ""
    return f"{label} spotted at {zone.lower()}, {ts:%H:%M}{suffix}."


class SecurityPipeline:
    def __init__(self, index: Optional[FrameIndex] = None, config: Optional[AgentConfig] = None,
                 describer: Optional[FrameDescriber] = None,
                 on_log: Optional[Callable[[str], None]] = None,
                 on_alert: Optional[Callable[[Alert], None]] = None):
        self.config = config or AgentConfig()
        self.index = index or FrameIndex()
        self.describer = describer or SimulatedDescriber()
        self.context = SecurityContext(self.config)
        self.rules = RuleEngine(self.config)
        self.on_log = on_log
        self.on_alert = on_alert
        self.latest_telemetry: Optional[Telemetry] = None

    # -------------------------------------------------------------- telemetry
    def process_telemetry(self, tel: Telemetry) -> list[Alert]:
        self.latest_telemetry = tel
        alerts = self.rules.evaluate_telemetry(tel, self.context)
        for a in alerts:
            self._emit_alert(a)
        return alerts

    # ------------------------------------------------------------------ frames
    def process_frame(self, frame: Frame) -> FrameResult:
        if not frame.description and frame.image_path:
            frame.description = self.describer.describe(frame)
        tel = self.latest_telemetry
        if tel is not None and abs(frame.timestamp - tel.timestamp) > STALE_TELEMETRY:
            tel = None  # do not trust an old position
        zone = tel.zone if tel else self._zone_from_text(frame.description)
        obs = Observation(frame, tel, zone, detect(frame.description))
        result = FrameResult(obs)
        self.context.observe_frame(frame.timestamp)
        self.index.add_observation(obs)

        for det in obs.detections:
            state = self.context.update(det, zone, frame.timestamp)
            msg = format_log(det.label, zone, frame.timestamp, det.action, det.confidence)
            result.logs.append(msg)
            self.index.add_log(frame.timestamp, msg, frame.frame_id, det.entity_key)
            if self.on_log:
                self.on_log(msg)
            alert = self.rules.evaluate(det, zone, frame.timestamp, state, self.context, frame.frame_id)
            if alert:
                result.alerts.append(alert)
                self._emit_alert(alert)
        return result

    def _emit_alert(self, alert: Alert) -> None:
        self.context.record_alert(alert)
        self.index.add_alert(alert)
        if self.on_alert:
            self.on_alert(alert)

    def _zone_from_text(self, description: str) -> str:
        """Fallback when no fresh telemetry: look for a zone name in the description."""
        text = description.lower()
        names = [z.name for z in self.config.zones]
        for name in names:
            if name.lower() in text:
                return name
        for name in names:  # "truck at gate" -> Main Gate
            if re.search(rf"\b{name.split()[-1].lower()}\b", text):
                return name
        return "Unknown"

    # ---------------------------------------------------------------- streams
    def run(self, feed: Iterable[FeedItem], realtime: bool = False, speed: float = 60.0,
            collect: bool = True) -> list[FrameResult]:
        """Process a feed. With `realtime`, sleep between items (speed = sim seconds per real second)."""
        results: list[FrameResult] = []
        prev_ts = None
        for item in feed:
            if realtime and prev_ts is not None:
                gap = (item.timestamp - prev_ts).total_seconds() / max(speed, 1e-6)
                _time.sleep(min(max(gap, 0.0), 2.0))
            prev_ts = item.timestamp
            if isinstance(item, Telemetry):
                self.process_telemetry(item)
            else:
                res = self.process_frame(item)
                if collect:
                    results.append(res)
        self.index.commit()
        return results
