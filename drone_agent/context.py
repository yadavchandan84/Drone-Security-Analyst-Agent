"""Running security context: what the agent remembers across the whole video.

The tracker re-identifies entities across frames using their `entity_key`
(e.g. ``vehicle:blue:ford:f150``), counts visits, measures dwell time per
zone (for loitering) and exposes a compact snapshot that is injected into the
LLM agent's prompt. Bulk history lives in the SQLite index; this object only
keeps bounded per-entity aggregates, so memory grows with the number of
distinct entities, not with the number of frames.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional

from .config import AgentConfig
from .models import Alert, Detection, Severity


@dataclass
class EntityState:
    entity_key: str
    label: str
    object_type: str
    first_seen: datetime
    last_seen: datetime
    first_zone: str
    sightings: int = 0
    entries: list[datetime] = field(default_factory=list)
    zones: dict[str, int] = field(default_factory=dict)
    dwell_zone: Optional[str] = None
    dwell_start: Optional[datetime] = None

    def dwell_minutes(self, now: datetime) -> float:
        if self.dwell_start is None:
            return 0.0
        return (now - self.dwell_start).total_seconds() / 60.0


class SecurityContext:
    def __init__(self, config: AgentConfig):
        self.config = config
        self.entities: dict[str, EntityState] = {}
        self.recent_alerts: list[Alert] = []   # bounded ring for prompt context
        self.alert_counts: dict[str, int] = {s.value: 0 for s in Severity}
        self.frames_seen = 0
        self.first_ts: Optional[datetime] = None
        self.last_ts: Optional[datetime] = None
        self._cooldowns: dict[tuple, datetime] = {}

    # ------------------------------------------------------------------ updates
    def observe_frame(self, ts: datetime) -> None:
        self.frames_seen += 1
        self.first_ts = self.first_ts or ts
        self.last_ts = ts

    def update(self, det: Detection, zone: str, ts: datetime) -> EntityState:
        """Register a sighting and return the entity's state *after* the update."""
        st = self.entities.get(det.entity_key)
        if st is None:
            st = EntityState(det.entity_key, det.label, det.object_type, ts, ts, zone)
            self.entities[det.entity_key] = st
        gap = (ts - st.last_seen).total_seconds() / 60.0
        if st.dwell_zone != zone or st.dwell_start is None or gap > self.config.presence_gap_minutes \
                or det.action in ("entering", "exiting"):
            st.dwell_zone, st.dwell_start = zone, ts
        if det.action == "entering":
            if not st.entries or (ts - st.entries[-1]) > timedelta(minutes=self.config.visit_gap_minutes):
                st.entries.append(ts)
        st.sightings += 1
        st.last_seen = ts
        st.zones[zone] = st.zones.get(zone, 0) + 1
        return st

    def record_alert(self, alert: Alert) -> None:
        self.alert_counts[alert.severity.value] += 1
        self.recent_alerts.append(alert)
        del self.recent_alerts[:-20]

    # --------------------------------------------------------------- cooldowns
    def in_cooldown(self, rule_id: str, entity: str, zone: str, ts: datetime) -> bool:
        last = self._cooldowns.get((rule_id, entity, zone))
        return last is not None and ts - last < timedelta(minutes=self.config.alert_cooldown_minutes)

    def start_cooldown(self, rule_id: str, entity: str, zone: str, ts: datetime) -> None:
        self._cooldowns[(rule_id, entity, zone)] = ts

    # ----------------------------------------------------------------- snapshot
    def snapshot(self, max_entities: int = 10) -> str:
        """A short, bounded text summary used as LLM context."""
        if not self.frames_seen:
            return "No frames processed yet."
        lines = [
            f"Frames processed: {self.frames_seen} ({self.first_ts:%H:%M}-{self.last_ts:%H:%M}).",
            "Alerts by severity: " + ", ".join(f"{k}={v}" for k, v in self.alert_counts.items() if v),
            "Most active entities:",
        ]
        top = sorted(self.entities.values(), key=lambda e: e.sightings, reverse=True)[:max_entities]
        for e in top:
            entries = f", entered {len(e.entries)}x" if e.entries else ""
            lines.append(f"- {e.label}: {e.sightings} sightings{entries}, first {e.first_seen:%H:%M} "
                         f"at {e.first_zone}, last {e.last_seen:%H:%M}")
        if self.recent_alerts:
            lines.append("Latest alerts:")
            lines += [f"- {a.timestamp:%H:%M} [{a.severity.value}] {a.message}" for a in self.recent_alerts[-5:]]
        return "\n".join(lines)
