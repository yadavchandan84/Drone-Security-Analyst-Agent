# Testing

```powershell
python -m pytest -q            # 68 tests, ~1 s, no network or API key needed
python -m pytest -v tests/test_rules.py
python scripts/benchmark.py --frames 100000
```

## Strategy
1. **Unit tests: detector** (`tests/test_detector.py`). The text-to-detection parser is the most brittle part, so it has the most direct tests: make/model normalisation (F-150 → F150), colour attached to the right object, multiple objects per frame, empty scenes, hedged captions, group sizes, hazards, query-term parsing.
2. **Scenario tests: rules** (`tests/test_rules.py`). The 24-hour scenario in `simulator.default_scenario()` is written so each rule fires at a known time. The tests assert both the alerts that must fire and the ones that must not: no alert for the daytime delivery or the known Tesla, and no duplicate loitering alerts.
3. **Boundary and dynamic-input tests.** Hand-built feeds check night-window edges (21:59 / 22:00 / 04:59 / 05:00), dwell-based loitering with no keyword, dwell reset after a gap, config overrides, missing telemetry, and geofence breach.
4. **Index tests** (`tests/test_indexing.py`): queries by time, object, zone, free text and windows that wrap midnight; persistence round-trip; text and JSON feed formats; a 3,000-frame randomised feed.
5. **Agent tests** (`tests/test_agent.py`): offline Q&A (inventory, search, counting, follow-up pronouns, night alerts, severity filter, recommendations, bounded history), plus the **LangChain tool loop** driven by a scripted fake chat model. The fake model checks that tool output is fed back to the model and the context snapshot is in the system prompt.

## Test-case catalogue

| Area | Test | Scenario / input | Expected |
|---|---|---|---|
| Logging | `test_truck_logged_correctly` | 12:00 "Blue Ford F150 parked at garage" | log `Blue Ford F150 spotted at garage, 12:00 (parked).` |
| Alert | `test_loitering_alert_at_midnight` | 00:01 "Person in dark hoodie loitering near main gate" | `Person loitering at main gate, 00:01.`, LOITERING + NIGHT_ACTIVITY → CRITICAL |
| Alert dedupe | `test_loitering_alert_is_not_repeated_during_cooldown` | same person 00:01–00:06 | exactly one alert |
| Pattern | `test_repeat_vehicle_alert_on_second_entry` | F150 enters 08:15 and 11:50 | `Blue Ford F150 entered twice today (08:15, 11:50).` at 11:50 |
| False positive | `test_known_vehicle_never_alerts` | owner's White Tesla enters/exits | no alerts |
| False positive | `test_daytime_delivery_is_not_an_alert` | 09:30 delivery at front door | no alert |
| Emergency | `test_fence_climbing_is_critical` | 03:40 person climbing fence | CRITICAL (suspicious + restricted + night) |
| Emergency | `test_fire_is_critical_hazard` | "Smoke and fire coming from the garage roof" | CRITICAL HAZARD |
| Context | `test_person_reidentified_across_the_day` | person in black jacket at 03:41 and 22:52 | 22:52 alert says "first at 03:41" |
| Dwell | `test_unknown_vehicle_dwell_at_night_is_loitering` | Black SUV 22:45–22:53 | "Black SUV loitering at main gate for 5 min" |
| Dwell | `test_duration_based_loitering_without_keyword` | "standing" at 13:00, 13:02, 13:04, 13:06 | one LOITERING alert at 13:06, "for 6 min" |
| Dwell | `test_gap_in_presence_resets_dwell` | sightings 30 min apart | no alert |
| Time edges | `test_night_window_boundaries` (6 cases) | person at 00:00, 21:59, 22:00, 04:59, 05:00, 12:00 | alert exactly for night times |
| Drone safety | `test_drone_safety_alerts`, `test_geofence_breach` | battery 18 %, altitude 135 m, position 1.2 km away | BATTERY_LOW, ALTITUDE_LIMIT, GEOFENCE_BREACH |
| Uncertainty | `test_low_confidence_detection_only_asks_for_review` | "Blurry frame, possibly a person near garage" | LOW review alert only |
| Config | `test_config_changes_behaviour` | threshold 3, empty known list | repeat alert on the 3rd entry |
| Robustness | `test_frame_without_telemetry_uses_description_zone` | "Blue truck at gate", no telemetry | zone = Main Gate |
| Index | `test_show_all_truck_events` | `object_query="truck"` | 6 F150 frames |
| Index | `test_window_wrapping_midnight` | vehicles 22:00 → 05:00 | 4 SUV frames |
| Index | `test_unparseable_object_falls_back_to_full_text` | "doorbell" | 1 frame through FTS5 |
| Input formats | `test_text_feed_format` | `Time: 00:01, Location: Gate` / `Frame 1: ...` | sample log and alert reproduced |
| Agent | `test_what_objects_were_in_the_video` | bonus question | lists the F150, SUV, hoodie person, dog, fox |
| Agent | `test_count_entries_and_follow_up` | "How many times did the blue Ford F150 enter today?" then "When was it last seen?" | "2 time(s) (08:15, 11:50)", then "last seen at 15:05 at Main Gate" |
| Agent (LLM) | `test_langchain_tool_loop` | scripted model calls `entity_history` | tool executed, result returned to model, final answer passed through |
| Scale | `test_random_feed_scales` | 3,000 random frames | indexed and queryable |

## Scalability results
`python scripts/benchmark.py --frames 100000` (Windows laptop, Python 3.11, SQLite 3.42):

```
Ingested 100,000 frames, 50,059 detections, 8,942 alerts in 12.9s -> 7,747 frames/s  (DB 46.3 MB)
Distinct tracked entities in memory: 72
Query latency (median of 5):
  object=truck (first 100)                       39.0 ms
  time 13:00-13:30                               26.5 ms
  zone=Main Gate + person                        39.4 ms
  full-text 'hoodie'                             14.5 ms
  alerts >= HIGH                                  0.5 ms
  entity stats (group by)                       201.2 ms
  agent: 'what objects were in the video?'      289.8 ms
LLM context snapshot size: 2402 chars (independent of frame count)
```

What this shows:
- 100k frames is about 28 hours at one frame per second. The pipeline handles that in 13 s, so the bottleneck in a real deployment is the VLM, not the analysis or the index.
- In-memory state grows with the number of distinct entities (72), not with the number of frames.
- The LLM context is the same size at 30 frames and at 100k frames.
- Whole-table aggregates (entity stats, about 200 ms) would be the first thing to precompute, using a materialised entity table updated on insert.

## Manual / exploratory checks
- `python -m drone_agent run --realtime --speed 1200` to watch alerts appear as a live stream.
- `python -m drone_agent chat --trace` to try free-form questions and see which tools were called.
- With `OPENAI_API_KEY` set, the same questions go through GPT-4o-mini. Check that the answers quote times that match `alerts` and `query` output.
