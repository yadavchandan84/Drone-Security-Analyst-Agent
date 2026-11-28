"""Predefined security and safety alert rules.

Every rule is a small pure function returning a `RuleHit` or None. The engine
runs all rules for a detection, drops hits that are still in cooldown, and
merges the rest into one alert: the most severe hit supplies the message and
recommendation, and two or more independent MEDIUM+ hits escalate severity by
one level (e.g. loitering *and* night-time -> CRITICAL).

The initial rule set was drafted with an AI assistant from the assignment
examples and then reviewed and tuned by hand.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Optional

from .config import AgentConfig
from .context import EntityState, SecurityContext
from .models import Alert, Detection, Severity, Telemetry


@dataclass
class RuleHit:
    rule_id: str
    severity: Severity
    message: str
    recommendation: str
    reason: str


@dataclass
class RuleInput:
    det: Detection
    zone: str
    ts: datetime
    state: EntityState
    config: AgentConfig

    @property
    def when(self) -> str:
        return self.ts.strftime("%H:%M")

    @property
    def where(self) -> str:
        return self.zone.lower()

    @property
    def confident(self) -> bool:
        return self.det.confidence >= self.config.min_alert_confidence

    @property
    def known_vehicle(self) -> bool:
        return self.det.entity_key in self.config.known_vehicles

    @property
    def short_label(self) -> str:
        if self.det.object_type == "person":
            return "Person" if self.det.count == 1 else f"Group of {self.det.count} people"
        return self.det.label


DetectionRule = Callable[[RuleInput], Optional[RuleHit]]
CRITICAL_CUES = {"climbing", "weapon", "fire"}


def rule_hazard(x: RuleInput) -> Optional[RuleHit]:
    if x.det.object_type != "hazard":
        return None
    return RuleHit("HAZARD", Severity.CRITICAL, f"{x.det.subtype.capitalize()} detected at {x.where}, {x.when}.",
                   "Call emergency services and notify the owner; drone keeps the area in view.",
                   f"{x.det.subtype} visible in frame")


def rule_suspicious_activity(x: RuleInput) -> Optional[RuleHit]:
    cues = [c for c in x.det.suspicious if not (c == "fire" and x.det.object_type == "hazard")]
    if not cues or not x.confident or x.det.object_type not in ("person", "vehicle"):
        return None
    sev = Severity.CRITICAL if CRITICAL_CUES & set(cues) else Severity.HIGH
    if x.det.action in ("climbing", "tampering"):
        what = f"{x.short_label} {x.det.action}"
    else:
        what = f"{x.det.label} with {', '.join(cues)}"
    return RuleHit("SUSPICIOUS_ACTIVITY", sev, f"{what} at {x.where}, {x.when}.",
                   "Notify the owner and on-call guard immediately; drone holds position and records.",
                   "suspicious cues: " + ", ".join(cues))


def rule_loitering(x: RuleInput) -> Optional[RuleHit]:
    d = x.det
    if not x.confident or d.object_type not in ("person", "vehicle"):
        return None
    # parked vehicles are normal by day; an unknown vehicle idling at night is not
    if d.object_type == "vehicle" and (x.known_vehicle or d.action in ("entering", "exiting")
                                       or not x.config.is_night(x.ts.time())):
        return None
    dwell = x.state.dwell_minutes(x.ts)
    rec = f"Hold the drone over {x.where}, switch on spotlight and speaker warning; notify the owner."
    if d.action == "loitering":
        return RuleHit("LOITERING", Severity.HIGH, f"{x.short_label} loitering at {x.where}, {x.when}.", rec,
                       "loitering behaviour described in frame")
    if dwell >= x.config.loiter_minutes:
        return RuleHit("LOITERING", Severity.HIGH,
                       f"{x.short_label} loitering at {x.where} for {dwell:.0f} min, {x.when}.", rec,
                       f"continuous presence for {dwell:.0f} min (threshold {x.config.loiter_minutes:.0f})")
    return None


def rule_night_activity(x: RuleInput) -> Optional[RuleHit]:
    if x.det.object_type != "person" or not x.confident or not x.config.is_night(x.ts.time()):
        return None
    return RuleHit("NIGHT_ACTIVITY", Severity.HIGH,
                   f"{x.short_label} detected at {x.where} during night hours, {x.when}.",
                   "Track the subject with the drone camera and notify the on-call guard.",
                   "person present during night hours")


def rule_restricted_zone(x: RuleInput) -> Optional[RuleHit]:
    if x.det.object_type != "person" or not x.confident or x.zone not in x.config.restricted_zones:
        return None
    return RuleHit("RESTRICTED_ZONE", Severity.HIGH, f"{x.short_label} in restricted zone ({x.where}), {x.when}.",
                   "Notify the guard; drone follows the subject until they leave the restricted area.",
                   f"{x.zone} is a restricted zone")


def rule_unknown_vehicle_night(x: RuleInput) -> Optional[RuleHit]:
    if x.det.object_type != "vehicle" or x.known_vehicle or not x.confident \
            or not x.config.is_night(x.ts.time()):
        return None
    return RuleHit("UNKNOWN_VEHICLE_NIGHT", Severity.MEDIUM, f"Unknown {x.det.label} at {x.where} at night, {x.when}.",
                   "Do a low zoom pass to capture the licence plate; keep the vehicle in view.",
                   "vehicle not on the known-vehicle list during night hours")


def rule_repeat_vehicle(x: RuleInput) -> Optional[RuleHit]:
    entries = x.state.entries
    if x.det.object_type != "vehicle" or x.known_vehicle or x.det.action != "entering" \
            or len(entries) < x.config.repeat_vehicle_threshold or entries[-1] != x.ts:
        return None
    n = len(entries)
    times = ", ".join(t.strftime("%H:%M") for t in entries)
    return RuleHit("REPEAT_VEHICLE", Severity.MEDIUM,
                   f"{x.det.label} entered {'twice' if n == 2 else f'{n} times'} today ({times}).",
                   "Confirm the visits are expected (contractor, delivery); add the vehicle to the known list if trusted.",
                   f"{n} entries today")


def rule_low_confidence(x: RuleInput) -> Optional[RuleHit]:
    if x.confident or x.det.object_type not in ("person", "vehicle"):
        return None
    return RuleHit("LOW_CONFIDENCE_REVIEW", Severity.LOW,
                   f"Possible {x.det.object_type} at {x.where} (low confidence), {x.when}.",
                   f"Schedule a low-altitude re-inspection pass of {x.where}.",
                   f"detection confidence {x.det.confidence:.2f}")


DEFAULT_RULES: list[DetectionRule] = [
    rule_hazard, rule_suspicious_activity, rule_loitering, rule_restricted_zone,
    rule_night_activity, rule_unknown_vehicle_night, rule_repeat_vehicle, rule_low_confidence,
]


class RuleEngine:
    def __init__(self, config: AgentConfig, rules: Optional[list[DetectionRule]] = None):
        self.config = config
        self.rules = rules if rules is not None else list(DEFAULT_RULES)

    def evaluate(self, det: Detection, zone: str, ts: datetime, state: EntityState,
                 ctx: SecurityContext, frame_id: Optional[int] = None) -> Optional[Alert]:
        x = RuleInput(det, zone, ts, state, self.config)
        hits = [h for rule in self.rules if (h := rule(x))]
        hits = [h for h in hits if not ctx.in_cooldown(h.rule_id, det.entity_key, zone, ts)]
        if not hits:
            return None
        for h in hits:
            ctx.start_cooldown(h.rule_id, det.entity_key, zone, ts)
        primary = max(hits, key=lambda h: h.severity.rank)  # max() keeps first on ties = rule order
        severity = primary.severity
        if sum(h.severity.rank >= Severity.MEDIUM.rank for h in hits) >= 2:
            severity = severity.escalate()
        reasons = [h.reason for h in hits]
        if det.object_type == "person" and det.clothing:
            reasons.insert(0, f"subject: {det.label.lower()}")
        # re-identification is only meaningful for entities with distinguishing attributes
        identifiable = not (det.entity_key.endswith(":unknown") or ":?:" in det.entity_key)
        if identifiable and state.sightings > 1:
            reasons.append(f"seen {state.sightings} times today, first at {state.first_seen:%H:%M} "
                           f"({state.first_zone.lower()})")
        return Alert([h.rule_id for h in hits], severity, primary.message, ts, zone, primary.recommendation,
                     reasons, frame_id, det.entity_key)

    # ---------------------------------------------------------- telemetry
    def evaluate_telemetry(self, tel: Telemetry, ctx: SecurityContext) -> list[Alert]:
        c, when, where = self.config, tel.timestamp.strftime("%H:%M"), tel.zone.lower()
        hits: list[RuleHit] = []
        if tel.battery_pct < c.battery_low_pct:
            hits.append(RuleHit("BATTERY_LOW", Severity.MEDIUM,
                                f"Drone battery low ({tel.battery_pct:.0f}%) at {where}, {when}.",
                                "Return to dock to recharge; patrol coverage paused.", "battery below threshold"))
        if tel.altitude_m > c.max_altitude_m:
            hits.append(RuleHit("ALTITUDE_LIMIT", Severity.MEDIUM,
                                f"Drone altitude {tel.altitude_m:.0f} m exceeds {c.max_altitude_m:.0f} m limit, {when}.",
                                "Descend to patrol altitude to stay within regulatory limits.", "altitude above limit"))
        elif tel.altitude_m < c.min_patrol_altitude_m and tel.zone != "Dock":
            hits.append(RuleHit("ALTITUDE_LOW", Severity.MEDIUM,
                                f"Drone flying unusually low ({tel.altitude_m:.0f} m) at {where}, {when}.",
                                "Climb to safe patrol altitude; check for obstacles.", "altitude below safe minimum"))
        dist = haversine_m(tel.lat, tel.lon, c.home_lat, c.home_lon)
        if dist > c.geofence_radius_m:
            hits.append(RuleHit("GEOFENCE_BREACH", Severity.HIGH,
                                f"Drone {dist:.0f} m from home, outside the {c.geofence_radius_m:.0f} m geofence, {when}.",
                                "Trigger return-to-home and check navigation.", "outside geofence"))
        alerts = []
        for h in hits:
            if ctx.in_cooldown(h.rule_id, tel.drone_id, "", tel.timestamp):
                continue
            ctx.start_cooldown(h.rule_id, tel.drone_id, "", tel.timestamp)
            alerts.append(Alert([h.rule_id], h.severity, h.message, tel.timestamp, tel.zone, h.recommendation,
                                [h.reason], None, tel.drone_id))
        return alerts


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))
