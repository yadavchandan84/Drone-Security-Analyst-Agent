# Feature Spec: Drone Security Analyst Agent

## Problem
A docked drone patrols a property several times a day and records hours of video plus telemetry.
Nobody watches all of it. Owners and guards need to (a) be told right away when something needs
action, and (b) be able to look back later ("did that blue pickup come back?") without scrubbing
through footage.

## Value to property owners
- **Automated 24/7 monitoring**: every frame is analysed, not just the moments someone happens to watch.
- **Immediate, explained alerts**: "Person loitering at main gate, 00:01", with the reasons and a recommended action, so owners can act without reviewing video.
- **Searchable memory of the property**: every frame is indexed by time, place and object. "Show all truck events" or "what happened at the gate after 22:00" returns results in milliseconds.
- **Pattern awareness**: the same vehicle or person is recognised across the day, so repeat visits and returning subjects are flagged ("Blue Ford F150 entered twice today").
- **Fewer false alarms**: known vehicles are excluded, cooldowns stop alert storms, and low-confidence detections ask for a re-inspection pass instead of raising an alarm.
- **Drone safety**: low battery, altitude limits and geofence breaches are alerted on the same channel.

## Users
Property owner (receives alerts, asks questions), security guard (acts on alerts), operator (tunes rules and known vehicles).

## Key requirements

| # | Requirement | Acceptance criteria | Where |
|---|---|---|---|
| R1 | **Detect and log objects and events with context** from telemetry and video frames | Each detection is logged with label, zone (from telemetry) and time, e.g. "Blue Ford F150 spotted at garage, 12:00". Vehicles are re-identified by colour, make and model. | `perception/detector.py`, `context.py`, `pipeline.py` |
| R2 | **Real-time rule-based alerts** | Alerts are raised during processing of the triggering frame (no batch step). Rules cover night activity, loitering (keyword or dwell ≥ 5 min), restricted zones, suspicious cues, unknown vehicles at night, repeat vehicles, hazards, low confidence, battery, altitude and geofence. Each alert has a severity, reasons and a recommendation. | `rules.py` |
| R3 | **Frame-by-frame index, queryable by time or object** | Every frame is stored with timestamp, telemetry and detections. Queries by time window (including across midnight), object ("truck"), zone, entity or free text. | `indexing.py`, `tools.py` |
| R4 (bonus) | **Summary and follow-up Q&A** | One-sentence day summary. The agent answers "What objects were in the video?" and follow-ups ("When was it last seen?"). | `summary.py`, `agent.py` |

## Non-goals (prototype)
Live RTSP ingestion, multi-drone fleets, face or licence-plate recognition, mobile push notifications.
See the "Future work" section of the report.
