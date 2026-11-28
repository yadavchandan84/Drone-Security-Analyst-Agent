from drone_agent import FrameIndex, SecurityPipeline
from drone_agent.simulator import default_scenario, load_feed, parse_text_feed, random_scenario, save_feed
from drone_agent.tools import AnalystTools


def test_every_frame_is_indexed_with_timestamp_and_telemetry(day_run):
    pipe, _, _ = day_run
    rows = pipe.index.query_frames(limit=1000)
    assert len(rows) == 32
    assert all(r["ts"].startswith("2025-01-15T") for r in rows)
    assert all(r["altitude_m"] is not None and r["zone"] for r in rows)


def test_show_all_truck_events(day_run):
    pipe, _, _ = day_run
    rows = pipe.index.query_frames(object_query="truck")
    assert len(rows) == 6
    assert all("F150" in r["description"] for r in rows)


def test_query_by_time_range(day_run):
    pipe, _, _ = day_run
    rows = pipe.index.query_frames(start="00:00", end="00:10")
    assert [r["frame_id"] for r in rows] == [1, 2, 3, 4, 5]


def test_query_by_zone_and_object(day_run):
    pipe, _, _ = day_run
    rows = pipe.index.query_frames(object_query="person", zone="main gate")
    assert {r["ts"][11:16] for r in rows} == {"00:01", "00:02", "00:04", "00:06", "22:52"}


def test_full_text_search(day_run):
    pipe, _, _ = day_run
    assert len(pipe.index.query_frames(text="hoodie")) == 4
    assert pipe.index.query_frames(text="fence")[0]["ts"][11:16] == "00:30"


def test_unparseable_object_falls_back_to_full_text(day_run):
    pipe, _, _ = day_run
    assert len(pipe.index.query_frames(object_query="doorbell")) == 1


def test_window_wrapping_midnight(day_run):
    pipe, _, _ = day_run
    res = AnalystTools(pipe.index).search_frames(object="vehicle", start_time="22:00", end_time="05:00")
    assert res["count"] == 4 and all(f["time"] >= "22:00" for f in res["frames"])


def test_entity_stats(day_run):
    pipe, _, _ = day_run
    f150 = next(e for e in pipe.index.entity_stats() if e["entity_key"] == "vehicle:blue:ford:f150")
    assert f150["sightings"] == 6 and f150["entering_frames"] == 2


def test_persistent_index_roundtrip(tmp_path):
    db = tmp_path / "idx.db"
    idx = FrameIndex(db)
    SecurityPipeline(idx).run(default_scenario())
    idx.close()
    reopened = FrameIndex(db)
    assert reopened.stats()["frames"] == 32
    assert len(reopened.query_frames(object_query="truck")) == 6


def test_text_feed_format():
    feed = parse_text_feed("""
        Time: 00:01, Location: Gate
        Frame 1: Person loitering at main gate
        Time: 12:00, Location: Garage, Altitude: 40, Battery: 75
        Frame 2: Blue Ford F150 parked at garage
    """)
    pipe = SecurityPipeline(FrameIndex(":memory:"))
    res = pipe.run(feed)
    assert res[0].alerts[0].message == "Person loitering at main gate, 00:01."
    assert res[1].logs == ["Blue Ford F150 spotted at garage, 12:00 (parked)."]


def test_json_feed_roundtrip(tmp_path):
    path = tmp_path / "feed.json"
    save_feed(default_scenario(), path)
    assert len(load_feed(path)) == len(default_scenario())


def test_random_feed_scales(tmp_path):
    pipe = SecurityPipeline(FrameIndex(tmp_path / "big.db"))
    pipe.run(random_scenario(3000, seed=1), collect=False)
    st = pipe.index.stats()
    assert st["frames"] == 3000 and st["detections"] > 1000
    assert pipe.index.query_frames(object_query="truck", limit=5)
