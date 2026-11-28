"""Alert rules, using both the full-day scenario and hand-built frames."""
from datetime import datetime

import pytest

from drone_agent import AgentConfig, FrameIndex, SecurityPipeline, Severity
from drone_agent.models import Frame, Telemetry

DAY = datetime(2025, 1, 15)


def at(hhmm):
    h, m = map(int, hhmm.split(":"))
    return DAY.replace(hour=h, minute=m)


def tel(hhmm, zone="Main Gate", **kw):
    vals = dict(timestamp=at(hhmm), zone=zone, lat=18.5208, lon=73.8561, altitude_m=35.0, battery_pct=80.0)
    vals.update(kw)
    return Telemetry(**vals)


def run(items, config=None):
    pipe = SecurityPipeline(FrameIndex(":memory:"), config)
    res = pipe.run(items)
    return pipe, [a for r in res for a in r.alerts]


# ------------------------------------------------------------ scenario-level
def test_truck_logged_correctly(day_run):
    _, logs, _ = day_run
    assert "Blue Ford F150 spotted at garage, 12:00 (parked)." in logs


def test_loitering_alert_at_midnight(day_run):
    _, _, alerts = day_run
    a = next(a for a in alerts if a.timestamp == at("00:01"))
    assert a.message == "Person loitering at main gate, 00:01."
    assert {"LOITERING", "NIGHT_ACTIVITY"} <= set(a.rule_ids)
    assert a.severity == Severity.CRITICAL  # two independent rules -> escalated from HIGH


def test_loitering_alert_is_not_repeated_during_cooldown(day_run):
    _, _, alerts = day_run
    hoodie = [a for a in alerts if a.entity_key == "person:dark hoodie"]
    assert len(hoodie) == 1


def test_repeat_vehicle_alert_on_second_entry(day_run):
    _, _, alerts = day_run
    a = next(a for a in alerts if "REPEAT_VEHICLE" in a.rule_ids)
    assert a.message == "Blue Ford F150 entered twice today (08:15, 11:50)."
    assert a.timestamp == at("11:50")


def test_known_vehicle_never_alerts(day_run):
    _, _, alerts = day_run
    assert not [a for a in alerts if a.entity_key == "vehicle:white:tesla:model 3"]


def test_daytime_delivery_is_not_an_alert(day_run):
    _, _, alerts = day_run
    assert not [a for a in alerts if a.timestamp == at("09:30")]


def test_fence_climbing_is_critical(day_run):
    _, _, alerts = day_run
    a = next(a for a in alerts if a.timestamp == at("03:40"))
    assert a.severity == Severity.CRITICAL and "SUSPICIOUS_ACTIVITY" in a.rule_ids


def test_person_reidentified_across_the_day(day_run):
    _, _, alerts = day_run
    a = next(a for a in alerts if a.timestamp == at("22:52"))
    assert any("first at 03:41" in r for r in a.reasons)


def test_unknown_vehicle_dwell_at_night_is_loitering(day_run):
    _, _, alerts = day_run
    assert any(a.message.startswith("Black SUV loitering at main gate") for a in alerts)


def test_drone_safety_alerts(day_run):
    pipe, _, _ = day_run
    rules = {a["rule_ids"] for a in pipe.index.query_alerts()}
    assert {"BATTERY_LOW", "ALTITUDE_LIMIT"} <= rules


def test_low_confidence_detection_only_asks_for_review(day_run):
    _, _, alerts = day_run
    a = next(a for a in alerts if a.timestamp == at("23:30"))
    assert a.rule_ids == ["LOW_CONFIDENCE_REVIEW"] and a.severity == Severity.LOW


# ---------------------------------------------------------------- boundaries
@pytest.mark.parametrize("hhmm,expect_alert", [
    ("00:00", True), ("21:59", False), ("22:00", True), ("04:59", True), ("05:00", False), ("12:00", False),
])
def test_night_window_boundaries(hhmm, expect_alert):
    _, alerts = run([tel(hhmm, "Front Door"), Frame(1, at(hhmm), "Person walking to the front door")])
    assert any("NIGHT_ACTIVITY" in a.rule_ids for a in alerts) == expect_alert


def test_duration_based_loitering_without_keyword():
    items = []
    for i, hhmm in enumerate(["13:00", "13:02", "13:04", "13:06"], start=1):
        items += [tel(hhmm), Frame(i, at(hhmm), "Man in grey jacket standing at main gate")]
    _, alerts = run(items)
    assert len(alerts) == 1 and alerts[0].rule_ids == ["LOITERING"]
    assert alerts[0].timestamp == at("13:06") and "for 6 min" in alerts[0].message


def test_gap_in_presence_resets_dwell():
    items = [tel("13:00"), Frame(1, at("13:00"), "Man in grey jacket standing at main gate"),
             tel("13:30"), Frame(2, at("13:30"), "Man in grey jacket standing at main gate")]
    _, alerts = run(items)
    assert alerts == []


def test_restricted_zone_daytime():
    _, alerts = run([tel("12:00", "Perimeter Fence"), Frame(1, at("12:00"), "Person walking along the fence")])
    assert alerts[0].rule_ids == ["RESTRICTED_ZONE"]


def test_fire_is_critical_hazard():
    _, alerts = run([tel("12:00", "Garage"), Frame(1, at("12:00"), "Smoke and fire coming from the garage roof")])
    assert alerts[0].severity == Severity.CRITICAL and "HAZARD" in alerts[0].rule_ids


def test_geofence_breach():
    pipe, _ = run([tel("12:00", lat=18.53, lon=73.86)])
    assert pipe.index.query_alerts()[0]["rule_ids"] == "GEOFENCE_BREACH"


def test_config_changes_behaviour():
    cfg = AgentConfig(known_vehicles=[], repeat_vehicle_threshold=3)
    items = []
    for i, hhmm in enumerate(["08:00", "09:00", "10:00"], start=1):
        items += [tel(hhmm), Frame(i, at(hhmm), "White Tesla Model 3 entering through main gate")]
    _, alerts = run(items, cfg)
    assert [a.timestamp for a in alerts if "REPEAT_VEHICLE" in a.rule_ids] == [at("10:00")]


def test_frame_without_telemetry_uses_description_zone():
    pipe, _ = run([Frame(1, at("12:00"), "Blue truck at gate")])
    assert pipe.index.query_frames()[0]["zone"] == "Main Gate"
