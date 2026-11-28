"""Video / day summarisation built from the index (no LLM needed).

The agent can optionally rewrite these with an LLM, but the facts always come
from here, so the summary cannot invent events.
"""
from __future__ import annotations

from collections import defaultdict

from .indexing import FrameIndex


def summarize_one_sentence(index: FrameIndex) -> str:
    st = index.stats()
    if not st["frames"]:
        return "No frames have been indexed yet."
    ents = index.entity_stats()
    vehicles = [e for e in ents if e["object_type"] == "vehicle"]
    people = [e for e in ents if e["object_type"] == "person"]
    alerts = index.query_alerts()
    repeat = max(vehicles, key=lambda e: e["entering_frames"] or 0, default=None)
    top_alert = max(alerts, key=lambda a: (a["severity_rank"], -alerts.index(a)), default=None)

    parts = [f"Between {st['first_ts'][11:16]} and {st['last_ts'][11:16]} the drone indexed {st['frames']} frames "
             f"across {len(st['zones'])} zones, tracking {len(vehicles)} distinct vehicles"]
    if repeat and (repeat["entering_frames"] or 0) >= 2:
        parts[-1] += f" (the {repeat['label']} entered {repeat['entering_frames']} times)"
    parts.append(f"{len(people)} distinct people")
    sentence = ", ".join(parts)
    if top_alert:
        sentence += (f", and raised {len(alerts)} alerts, the most serious being "
                     f"\"{top_alert['message'].rstrip('.')}\" ({top_alert['severity']})")
    return sentence + "."


def detailed_summary(index: FrameIndex) -> str:
    lines = [summarize_one_sentence(index), ""]
    alerts = index.query_alerts()
    if alerts:
        lines.append("Alerts:")
        for a in alerts:
            lines.append(f"  {a['ts'][11:16]} [{a['severity']:<8}] {a['message']}")
        lines.append("")
    lines.append("Activity by part of day:")
    buckets: dict[str, list[str]] = defaultdict(list)
    for log in index.logs():
        h = int(log["ts"][11:13])
        part = "Night (22-05)" if h >= 22 or h < 5 else "Morning (05-12)" if h < 12 else \
            "Afternoon (12-17)" if h < 17 else "Evening (17-22)"
        buckets[part].append(log["message"])
    for part in ("Night (22-05)", "Morning (05-12)", "Afternoon (12-17)", "Evening (17-22)"):
        if buckets.get(part):
            lines.append(f"  {part}: {len(buckets[part])} sightings, e.g. {buckets[part][0]}")
    recs = recommendations(index)
    if recs:
        lines += ["", "Recommended actions:"] + [f"  - {r}" for r in recs]
    return "\n".join(lines)


def recommendations(index: FrameIndex, limit: int = 5) -> list[str]:
    """Unique recommendations, most severe alerts first."""
    seen, out = set(), []
    for a in sorted(index.query_alerts(), key=lambda a: -a["severity_rank"]):
        rec = a["recommendation"]
        if rec and rec not in seen:
            seen.add(rec)
            out.append(f"{rec} (re: {a['message']})")
        if len(out) >= limit:
            break
    return out
