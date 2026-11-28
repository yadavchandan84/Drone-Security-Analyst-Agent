# Demo video script (record with voiceover)

Before recording: activate `.venv`. Optionally set `OPENAI_API_KEY` for part 3.
Increase the terminal font size.

## Video 1: Processing telemetry and video (about 3 min)
```powershell
python -m drone_agent run --realtime --speed 1200
```
Say: what the feed contains (telemetry + frame descriptions), and that each frame is fused with the drone's
current zone. Point at:
- the log line `Blue Ford F150 spotted at garage, 12:00` (required sample)
- `Person loitering at main gate, 00:01`: two rules fired, so severity escalated to CRITICAL. Explain the reasons and the recommendation.
- no further alerts for the same person at 00:02–00:06 (cooldown)
- `Blue Ford F150 entered twice today`: context across the day
- 22:52: the person in the black jacket was first seen at 03:41 (re-identification)
- 23:30: low-confidence frame → re-inspection, not an alarm
- drone safety alerts (altitude, battery)
- the one-sentence summary at the end

Also show `python -m drone_agent --db data/sample.db run --feed data/sample_feed.txt` to show the assignment's text format.

## Video 2: Frame-by-frame index (about 2 min)
```powershell
python -m drone_agent query --object truck
python -m drone_agent query --object person --from 22:00 --to 05:00
python -m drone_agent query --zone "Main Gate" --from 22:00
python -m drone_agent query --text hoodie
python -m drone_agent alerts --min-severity HIGH
python -m drone_agent summary --detailed
```
Say: the SQLite schema (frames, detections, alerts, FTS5), and that the same detector parses the query ("truck" →
vehicle/truck). Free text falls back to FTS5.

## Video 3: Agent Q&A and context (about 3 min)
```powershell
python -m drone_agent chat --trace
```
Ask: `What objects were in the video?` · `How many times did the blue Ford F150 enter today?` ·
`When was it last seen?` (follow-up) · `Any alerts at night?` · `What should I do?` · `Summarize the video`.
Show `--trace` (which tools were called). If you have a key, repeat with `--llm openai` and explain the bounded
context: snapshot + last 6 turns + tool results, never the whole log.

## Video 4: Tests and scalability (about 2 min)
```powershell
python -m pytest -v
python scripts/benchmark.py --frames 100000
```
Say: about 7.7k frames/s, millisecond queries, memory bounded by distinct entities, and a fixed snapshot size.
