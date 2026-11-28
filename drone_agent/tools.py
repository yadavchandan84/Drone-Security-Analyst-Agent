"""Query tools shared by the LLM agent (as LangChain tools) and the offline analyst.

Each tool returns plain JSON-serialisable data with a bounded size, so tool
results never flood the LLM context window.
"""
from __future__ import annotations

from typing import Optional

from .indexing import FrameIndex
from .summary import detailed_summary, recommendations, summarize_one_sentence

NIGHT = ("22:00", "05:00")


def _windows(start: Optional[str], end: Optional[str]) -> list[tuple[Optional[str], Optional[str]]]:
    """Split a window that wraps midnight (22:00 -> 05:00) into two ranges."""
    if start and end and len(start) <= 5 and len(end) <= 5 and start.zfill(5) > end.zfill(5):
        return [(start, "23:59:59"), ("00:00", end)]
    return [(start, end)]


class AnalystTools:
    def __init__(self, index: FrameIndex):
        self.index = index

    def search_frames(self, object: Optional[str] = None, zone: Optional[str] = None,
                      start_time: Optional[str] = None, end_time: Optional[str] = None,
                      text: Optional[str] = None, limit: int = 25) -> dict:
        """Search indexed video frames. `object` like 'truck', 'blue ford f150', 'person', 'dog';
        `zone` like 'Main Gate'; times as HH:MM (a window may wrap midnight, e.g. 22:00-05:00);
        `text` is free-text over frame descriptions (e.g. 'hoodie')."""
        rows: list[dict] = []
        for s, e in _windows(start_time, end_time):
            rows += self.index.query_frames(start=s, end=e, object_query=object, zone=zone, text=text, limit=limit)
        rows.sort(key=lambda r: r["ts"])
        return {
            "count": len(rows),
            "frames": [{"time": r["ts"][11:16], "frame_id": r["frame_id"], "zone": r["zone"],
                        "description": r["description"],
                        "objects": sorted({d["label"] for d in r["detections"]})} for r in rows[:limit]],
        }

    def get_alerts(self, min_severity: str = "LOW", start_time: Optional[str] = None,
                   end_time: Optional[str] = None) -> dict:
        """List alerts at or above `min_severity` (LOW, MEDIUM, HIGH, CRITICAL), optionally in a time window."""
        rows: list[dict] = []
        for s, e in _windows(start_time, end_time):
            rows += self.index.query_alerts(min_severity=min_severity, start=s, end=e)
        rows.sort(key=lambda r: r["ts"])
        return {"count": len(rows), "alerts": [
            {"time": a["ts"][11:16], "severity": a["severity"], "message": a["message"], "zone": a["zone"],
             "rules": a["rule_ids"], "reasons": a["reasons"], "recommendation": a["recommendation"]}
            for a in rows[:50]]}

    def entity_history(self, object: str) -> dict:
        """Every sighting of the entities matching `object` (e.g. 'blue ford f150', 'black suv',
        'person in dark hoodie'): times, zones, actions, number of entries."""
        out = []
        for ent in self.index.find_entities(object)[:5]:
            rows = self.index.conn.execute(
                "SELECT ts, zone, action FROM detections WHERE entity_key = ? ORDER BY ts", (ent["entity_key"],)
            ).fetchall()
            out.append({
                "entity": ent["label"], "entity_key": ent["entity_key"], "sightings": ent["sightings"],
                "entries": ent["entering_frames"], "exits": ent["exiting_frames"],
                "first_seen": ent["first_seen"][11:16], "last_seen": ent["last_seen"][11:16],
                "zones": ent["zones"].split(","),
                "timeline": [{"time": r["ts"][11:16], "zone": r["zone"], "action": r["action"]} for r in rows[:40]],
            })
        return {"matches": len(out), "entities": out}

    def list_objects(self) -> dict:
        """Inventory of everything detected: counts per object type and the distinct entities seen."""
        return {
            "by_type": self.index.object_counts(),
            "entities": [{"entity": e["label"], "type": e["object_type"], "sightings": e["sightings"],
                          "first_seen": e["first_seen"][11:16], "last_seen": e["last_seen"][11:16]}
                         for e in self.index.entity_stats()[:30]],
        }

    def video_summary(self, detailed: bool = False) -> dict:
        """One-sentence summary of the whole video/day; `detailed=True` adds alerts, activity and actions."""
        return {"summary": detailed_summary(self.index) if detailed else summarize_one_sentence(self.index)}

    def recommend_actions(self) -> dict:
        """Recommended follow-up actions derived from the alerts, most severe first."""
        return {"recommendations": recommendations(self.index)}

    def as_langchain_tools(self) -> list:
        from langchain_core.tools import StructuredTool

        fns = [self.search_frames, self.get_alerts, self.entity_history, self.list_objects,
               self.video_summary, self.recommend_actions]
        return [StructuredTool.from_function(func=f, name=f.__name__, description=f.__doc__) for f in fns]
