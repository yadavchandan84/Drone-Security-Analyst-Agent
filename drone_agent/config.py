"""Property and rule configuration. Loadable from JSON so owners can tune it."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import time
from pathlib import Path


@dataclass
class Zone:
    name: str
    lat: float
    lon: float


DEFAULT_ZONES = [
    Zone("Dock", 18.52040, 73.85670),
    Zone("Main Gate", 18.52080, 73.85610),
    Zone("Driveway", 18.52065, 73.85640),
    Zone("Garage", 18.52050, 73.85700),
    Zone("Front Door", 18.52030, 73.85650),
    Zone("Back Yard", 18.52000, 73.85690),
    Zone("Perimeter Fence", 18.51990, 73.85620),
]


@dataclass
class AgentConfig:
    property_name: str = "Sunrise Villa"
    home_lat: float = 18.52040
    home_lon: float = 73.85670
    geofence_radius_m: float = 250.0
    zones: list[Zone] = field(default_factory=lambda: list(DEFAULT_ZONES))

    night_start: time = time(22, 0)
    night_end: time = time(5, 0)
    loiter_minutes: float = 5.0           # dwell needed for duration-based loitering
    presence_gap_minutes: float = 6.0     # sightings closer than this count as continuous presence
    visit_gap_minutes: float = 2.0        # two "entering" sightings closer than this are one visit
    repeat_vehicle_threshold: int = 2
    alert_cooldown_minutes: float = 10.0
    min_alert_confidence: float = 0.6
    restricted_zones: list[str] = field(default_factory=lambda: ["Perimeter Fence"])
    known_vehicles: list[str] = field(default_factory=lambda: ["vehicle:white:tesla:model 3"])

    battery_low_pct: float = 20.0
    max_altitude_m: float = 120.0
    min_patrol_altitude_m: float = 5.0

    def is_night(self, t: time) -> bool:
        if self.night_start <= self.night_end:
            return self.night_start <= t < self.night_end
        return t >= self.night_start or t < self.night_end

    @classmethod
    def from_json(cls, path: str | Path) -> "AgentConfig":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        for key in ("night_start", "night_end"):
            if key in raw:
                raw[key] = time.fromisoformat(raw[key])
        if "zones" in raw:
            raw["zones"] = [Zone(**z) for z in raw["zones"]]
        return cls(**raw)

    def to_json(self) -> str:
        data = asdict(self)
        data["night_start"] = self.night_start.strftime("%H:%M")
        data["night_end"] = self.night_end.strftime("%H:%M")
        return json.dumps(data, indent=2)
