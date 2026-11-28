"""Simulated drone feed: telemetry + text-described video frames.

Three sources are supported:
* `default_scenario()` – a hand-written 24-hour day at one property that
  exercises every rule (night loitering, repeat vehicle, fence climbing,
  low battery, ...). Deterministic, used by the demo and tests.
* `random_scenario(n, seed)` – a large randomised feed for scalability tests.
* `parse_text_feed(text)` – the plain-text format from the assignment, e.g.
  ``Time: 00:01, Location: Main Gate`` / ``Frame 1: Blue truck at gate``.
"""
from __future__ import annotations

import json
import random
import re
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Iterable, Iterator, Union

from .config import DEFAULT_ZONES, Zone
from .models import Frame, Telemetry

FeedItem = Union[Telemetry, Frame]
DEFAULT_DATE = date(2025, 1, 15)
ZONES = {z.name: z for z in DEFAULT_ZONES}

# (HH:MM, zone, frame description). Description None = telemetry-only sample.
DEFAULT_TIMELINE: list[tuple[str, str, str | None]] = [
    ("00:00", "Main Gate", "Main gate closed, no activity, street lights on"),
    ("00:01", "Main Gate", "Person in dark hoodie loitering near main gate"),
    ("00:02", "Main Gate", "Person in dark hoodie standing at main gate, looking around"),
    ("00:04", "Main Gate", "Person in dark hoodie standing at main gate"),
    ("00:06", "Main Gate", "Person in dark hoodie walking away from main gate along the street"),
    ("00:30", "Perimeter Fence", "Fox running along the perimeter fence"),
    ("02:15", "Back Yard", "Empty back yard, motion light off"),
    ("03:40", "Perimeter Fence", "Person climbing the perimeter fence"),
    ("03:41", "Back Yard", "Person in black jacket walking across back yard toward the shed"),
    ("03:45", "Back Yard", "Back yard quiet, no activity"),
    ("06:30", "Driveway", "White Tesla Model 3 parked in driveway"),
    ("07:45", "Main Gate", "White Tesla Model 3 exiting through main gate"),
    ("08:15", "Main Gate", "Blue Ford F150 pickup truck entering through main gate"),
    ("08:17", "Driveway", "Blue Ford F150 parked in driveway, man in orange vest unloading tools"),
    ("09:30", "Front Door", "Delivery person in brown uniform dropping a package at front door"),
    ("09:31", "Driveway", "Brown delivery van exiting via driveway"),
    ("10:05", "Main Gate", "Blue Ford F150 exiting through main gate"),
    ("11:50", "Main Gate", "Blue Ford F150 entering through main gate"),
    ("12:00", "Garage", "Blue Ford F150 parked at garage"),
    ("13:20", "Driveway", "Red Toyota Camry sedan parked briefly in driveway"),
    ("13:25", "Front Door", "Woman in red coat ringing the doorbell at front door"),
    ("13:30", "Main Gate", "Red Toyota Camry exiting through main gate"),
    ("14:00", "Back Yard", None),   # telemetry spike: altitude 135 m
    ("15:05", "Main Gate", "Blue Ford F150 exiting through main gate"),
    ("16:40", "Back Yard", "Dog walking in back yard"),
    ("18:10", "Main Gate", "White Tesla Model 3 entering through main gate"),
    ("18:12", "Garage", "White Tesla Model 3 parked at garage"),
    ("21:30", "Driveway", "Driveway quiet, no activity"),   # battery 18 %
    ("22:45", "Main Gate", "Black SUV with no plates parked outside main gate, engine running"),
    ("22:50", "Main Gate", "Black SUV still parked outside main gate"),
    ("22:52", "Main Gate", "Black SUV still parked outside main gate, person in black jacket looking through the gate"),
    ("22:53", "Main Gate", "Black SUV driving away from main gate"),
    ("23:30", "Garage", "Blurry frame, possibly a person near garage"),
]
TELEMETRY_OVERRIDES = {"14:00": {"altitude_m": 135.0}, "21:30": {"battery_pct": 18.0}}


def _telemetry(ts: datetime, zone: Zone, rng: random.Random, **overrides) -> Telemetry:
    minutes = ts.hour * 60 + ts.minute
    values = dict(
        timestamp=ts, zone=zone.name,
        lat=round(zone.lat + rng.uniform(-0.00003, 0.00003), 6),
        lon=round(zone.lon + rng.uniform(-0.00003, 0.00003), 6),
        altitude_m=0.0 if zone.name == "Dock" else round(rng.uniform(28, 45), 1),
        battery_pct=round(100 - (minutes % 240) / 240 * 70, 1),  # recharges on dock every 4 h
        heading_deg=round(rng.uniform(0, 360), 1),
    )
    values.update(overrides)
    return Telemetry(**values)


def default_scenario(day: date = DEFAULT_DATE, seed: int = 7) -> list[FeedItem]:
    rng = random.Random(seed)
    feed: list[FeedItem] = []
    frame_id = 1
    for hhmm, zone_name, desc in DEFAULT_TIMELINE:
        ts = datetime.combine(day, time.fromisoformat(hhmm))
        feed.append(_telemetry(ts, ZONES[zone_name], rng, **TELEMETRY_OVERRIDES.get(hhmm, {})))
        if desc is not None:
            feed.append(Frame(frame_id, ts, desc))
            frame_id += 1
    return feed


_RANDOM_EVENTS = [
    ("Main Gate", "{color} {vehicle} entering through main gate"),
    ("Main Gate", "{color} {vehicle} exiting through main gate"),
    ("Driveway", "{color} {vehicle} parked in driveway"),
    ("Garage", "{color} {vehicle} parked at garage"),
    ("Front Door", "Delivery person in {color} uniform dropping a package at front door"),
    ("Front Door", "Person in {color} jacket ringing the doorbell"),
    ("Main Gate", "Person in {color} hoodie loitering near main gate"),
    ("Perimeter Fence", "Person climbing the perimeter fence"),
    ("Back Yard", "{animal} walking in back yard"),
    ("Back Yard", "Person in {color} jacket walking across back yard"),
    ("Driveway", "Driveway quiet, no activity"),
    ("Garage", "Garage door closed, no activity"),
    ("Perimeter Fence", "Perimeter fence intact, no activity"),
]
_VEHICLES = ["Ford F150", "Toyota Camry", "Honda Civic", "SUV", "pickup truck", "van", "Tesla Model 3", "sedan"]
_COLORS = ["blue", "red", "white", "black", "silver", "green"]
_ANIMALS = ["Dog", "Cat", "Fox", "Deer"]


def random_scenario(n_frames: int, seed: int = 42, day: date = DEFAULT_DATE,
                    interval_s: float | None = None) -> Iterator[FeedItem]:
    """Stream `n_frames` frames (plus one telemetry sample each) spread over the day."""
    rng = random.Random(seed)
    step = interval_s if interval_s is not None else 86400 / max(n_frames, 1)
    start = datetime.combine(day, time(0, 0))
    weights = [6, 6, 4, 4, 3, 3, 1, 0.3, 2, 1, 12, 12, 12]
    for i in range(n_frames):
        ts = start + timedelta(seconds=i * step)
        zone_name, tmpl = rng.choices(_RANDOM_EVENTS, weights=weights)[0]
        desc = tmpl.format(color=rng.choice(_COLORS), vehicle=rng.choice(_VEHICLES), animal=rng.choice(_ANIMALS))
        yield _telemetry(ts, ZONES[zone_name], rng)
        yield Frame(i + 1, ts, desc)


_TIME_LINE = re.compile(r"time:\s*(?P<t>\d{1,2}:\d{2}(?::\d{2})?)(?P<rest>.*)", re.I)
_KV = re.compile(r"(\w[\w ]*?):\s*([^,]+)")
_FRAME_LINE = re.compile(r"frame\s*(?P<id>\d+)\s*(?:\((?P<t>\d{1,2}:\d{2})\))?\s*:\s*(?P<desc>.+)", re.I)


def parse_text_feed(text: str, day: date = DEFAULT_DATE) -> list[FeedItem]:
    """Parse the assignment's plain text feed format.

    Telemetry lines:  ``Time: 00:01, Location: Main Gate, Altitude: 40, Battery: 80``
    Frame lines:      ``Frame 1: Person loitering at main gate``
    A frame takes the time of the most recent telemetry line (or ``Frame 3 (00:05): ...``).
    """
    feed: list[FeedItem] = []
    current_ts = datetime.combine(day, time(0, 0))
    rng = random.Random(0)
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if (m := _TIME_LINE.match(line)):
            t = m.group("t")
            current_ts = datetime.combine(day, time.fromisoformat(t if len(t.split(":")[0]) == 2 else "0" + t))
            kv = {k.strip().lower(): v.strip() for k, v in _KV.findall(m.group("rest"))}
            zone_name = _match_zone(kv.get("location", "Dock"))
            overrides = {}
            if "altitude" in kv:
                overrides["altitude_m"] = float(re.sub(r"[^\d.]", "", kv["altitude"]))
            if "battery" in kv:
                overrides["battery_pct"] = float(re.sub(r"[^\d.]", "", kv["battery"]))
            feed.append(_telemetry(current_ts, ZONES[zone_name], rng, **overrides))
        elif (m := _FRAME_LINE.match(line)):
            ts = current_ts
            if m.group("t"):
                t = m.group("t")
                ts = datetime.combine(day, time.fromisoformat(t if len(t.split(":")[0]) == 2 else "0" + t))
            feed.append(Frame(int(m.group("id")), ts, m.group("desc").strip()))
    return feed


def _match_zone(name: str) -> str:
    n = name.lower().strip()
    for z in ZONES:
        if z.lower() == n:
            return z
    for z in ZONES:  # "Gate" -> "Main Gate", "fence" -> "Perimeter Fence"
        if n in z.lower() or z.lower() in n:
            return z
    return "Dock"


# ------------------------------------------------------------------ JSON I/O
def save_feed(feed: Iterable[FeedItem], path: str | Path) -> None:
    items = []
    for it in feed:
        if isinstance(it, Telemetry):
            items.append({"type": "telemetry", **{k: (v.isoformat() if isinstance(v, datetime) else v)
                                                  for k, v in it.__dict__.items()}})
        else:
            items.append({"type": "frame", "frame_id": it.frame_id, "timestamp": it.timestamp.isoformat(),
                          "description": it.description, "image_path": it.image_path, "source": it.source})
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(items, indent=1), encoding="utf-8")


def load_feed(path: str | Path) -> list[FeedItem]:
    p = Path(path)
    if p.suffix.lower() == ".txt":
        return parse_text_feed(p.read_text(encoding="utf-8"))
    out: list[FeedItem] = []
    for it in json.loads(p.read_text(encoding="utf-8")):
        kind = it.pop("type")
        it["timestamp"] = datetime.fromisoformat(it["timestamp"])
        out.append(Telemetry(**it) if kind == "telemetry" else Frame(**it))
    return out
