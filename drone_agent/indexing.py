"""Frame-by-frame index on SQLite.

Tables
------
frames      one row per frame, with fused telemetry (zone, position, altitude, battery)
detections  one row per detected object, with structured attributes and entity_key
alerts      every alert raised
event_log   the human-readable log lines
frames_fts  FTS5 full-text index over frame descriptions and zones

Structured queries (time range, object, zone, entity) hit B-tree indexes;
free-text queries ("hoodie", "fence") hit the FTS5 index. SQLite needs no
server, ships with Python and handles millions of rows on a laptop, which
fits a single docked drone. The schema maps 1:1 onto Postgres if needed.
"""
from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, time
from pathlib import Path
from typing import Iterable, Optional

from .models import Alert, Observation, Severity
from .perception.detector import parse_query_terms

SCHEMA = """
CREATE TABLE IF NOT EXISTS frames (
    frame_id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL,
    zone TEXT,
    lat REAL, lon REAL, altitude_m REAL, battery_pct REAL,
    description TEXT,
    source TEXT,
    image_path TEXT
);
CREATE INDEX IF NOT EXISTS idx_frames_ts ON frames(ts);
CREATE INDEX IF NOT EXISTS idx_frames_zone ON frames(zone, ts);

CREATE TABLE IF NOT EXISTS detections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    frame_id INTEGER NOT NULL REFERENCES frames(frame_id),
    ts TEXT NOT NULL,
    zone TEXT,
    object_type TEXT, subtype TEXT, color TEXT, make TEXT, model TEXT,
    action TEXT, clothing TEXT, count INTEGER,
    label TEXT, entity_key TEXT, confidence REAL, suspicious TEXT
);
CREATE INDEX IF NOT EXISTS idx_det_type ON detections(object_type, ts);
CREATE INDEX IF NOT EXISTS idx_det_subtype ON detections(subtype, ts);
CREATE INDEX IF NOT EXISTS idx_det_entity ON detections(entity_key, ts);

CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL, severity TEXT, severity_rank INTEGER, rule_ids TEXT, message TEXT,
    zone TEXT, frame_id INTEGER, entity_key TEXT, recommendation TEXT, reasons TEXT
);
CREATE INDEX IF NOT EXISTS idx_alerts_ts ON alerts(ts);

CREATE TABLE IF NOT EXISTS event_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, frame_id INTEGER, entity_key TEXT, message TEXT
);

CREATE VIRTUAL TABLE IF NOT EXISTS frames_fts USING fts5(description, zone, content='');
"""


def _iso(ts: datetime) -> str:
    return ts.isoformat(timespec="seconds")


def parse_time_arg(value: Optional[str], ref_date: Optional[str]) -> Optional[str]:
    """Accept 'HH:MM' (on the index's date) or a full ISO timestamp."""
    if not value:
        return None
    if re.fullmatch(r"\d{1,2}:\d{2}(:\d{2})?", value):
        t = time.fromisoformat(value if len(value.split(":")[0]) == 2 else "0" + value)
        return f"{ref_date}T{t.isoformat()}" if ref_date else t.isoformat()
    return datetime.fromisoformat(value).isoformat(timespec="seconds")


class FrameIndex:
    def __init__(self, path: str | Path = ":memory:", reset: bool = False):
        self.path = str(path)
        if reset and self.path != ":memory:" and Path(self.path).exists():
            Path(self.path).unlink()
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        # check_same_thread=False: web UIs (Streamlit) reuse the index across worker threads
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.executescript(SCHEMA)
        self._pending = 0

    # ------------------------------------------------------------------ writes
    def add_observation(self, obs: Observation) -> None:
        f, t = obs.frame, obs.telemetry
        self.conn.execute(
            "INSERT INTO frames VALUES (?,?,?,?,?,?,?,?,?,?)",
            (f.frame_id, _iso(f.timestamp), obs.zone, t.lat if t else None, t.lon if t else None,
             t.altitude_m if t else None, t.battery_pct if t else None, f.description, f.source, f.image_path),
        )
        self.conn.execute("INSERT INTO frames_fts(rowid, description, zone) VALUES (?,?,?)",
                          (f.frame_id, f.description, obs.zone))
        self.conn.executemany(
            "INSERT INTO detections (frame_id, ts, zone, object_type, subtype, color, make, model, action, "
            "clothing, count, label, entity_key, confidence, suspicious) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(f.frame_id, _iso(f.timestamp), obs.zone, d.object_type, d.subtype, d.color, d.make, d.model,
              d.action, d.clothing, d.count, d.label, d.entity_key, d.confidence, ",".join(d.suspicious))
             for d in obs.detections],
        )
        self._tick()

    def add_alert(self, a: Alert) -> None:
        self.conn.execute(
            "INSERT INTO alerts (ts, severity, severity_rank, rule_ids, message, zone, frame_id, entity_key, "
            "recommendation, reasons) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (_iso(a.timestamp), a.severity.value, a.severity.rank, ",".join(a.rule_ids), a.message, a.zone,
             a.frame_id, a.entity_key, a.recommendation, json.dumps(a.reasons)),
        )
        self._tick()

    def add_log(self, ts: datetime, message: str, frame_id: Optional[int] = None, entity_key: Optional[str] = None):
        self.conn.execute("INSERT INTO event_log (ts, frame_id, entity_key, message) VALUES (?,?,?,?)",
                          (_iso(ts), frame_id, entity_key, message))
        self._tick()

    def _tick(self, every: int = 500) -> None:
        self._pending += 1
        if self._pending >= every:
            self.commit()

    def commit(self) -> None:
        self.conn.commit()
        self._pending = 0

    def close(self) -> None:
        self.commit()
        self.conn.close()

    # ------------------------------------------------------------------- reads
    @property
    def ref_date(self) -> Optional[str]:
        row = self.conn.execute("SELECT MIN(ts) FROM frames").fetchone()
        return row[0][:10] if row and row[0] else None

    def query_frames(self, start: Optional[str] = None, end: Optional[str] = None,
                     object_query: Optional[str] = None, zone: Optional[str] = None,
                     text: Optional[str] = None, entity_key: Optional[str] = None,
                     limit: int = 200) -> list[dict]:
        """Frames matching all given filters, each with its detections.

        object_query is parsed with the same detector used on frames, so
        "trucks", "blue ford" or "people" become structured filters. If it
        cannot be parsed it falls back to full-text search.
        """
        ref = self.ref_date
        where, params = [], []
        start_iso, end_iso = parse_time_arg(start, ref), parse_time_arg(end, ref)
        if start_iso:
            where.append("f.ts >= ?"); params.append(start_iso)
        if end_iso:
            where.append("f.ts <= ?"); params.append(end_iso)
        if zone:
            where.append("LOWER(f.zone) = LOWER(?)"); params.append(zone)

        det_filters = parse_query_terms(object_query) if object_query else {}
        if object_query and not det_filters:
            text = f"{text} {object_query}".strip() if text else object_query
        if entity_key:
            det_filters["entity_key"] = entity_key
        if det_filters:
            clauses = []
            for k, v in det_filters.items():
                clauses.append(f"LOWER(d.{k}) = LOWER(?)"); params.append(v)
            where.append("f.frame_id IN (SELECT d.frame_id FROM detections d WHERE " + " AND ".join(clauses) + ")")
        if text:
            fts = _fts_query(text)
            if fts:
                where.append("f.frame_id IN (SELECT rowid FROM frames_fts WHERE frames_fts MATCH ?)")
                params.append(fts)
        sql = "SELECT f.* FROM frames f"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY f.ts LIMIT ?"
        params.append(limit)
        frames = [dict(r) for r in self.conn.execute(sql, params)]
        if frames:
            ids = [f["frame_id"] for f in frames]
            dets: dict[int, list] = {}
            for chunk in range(0, len(ids), 900):
                part = ids[chunk:chunk + 900]
                q = f"SELECT * FROM detections WHERE frame_id IN ({','.join('?' * len(part))})"
                for r in self.conn.execute(q, part):
                    dets.setdefault(r["frame_id"], []).append(dict(r))
            for f in frames:
                f["detections"] = dets.get(f["frame_id"], [])
        return frames

    def query_alerts(self, min_severity: str | Severity = Severity.INFO, start: Optional[str] = None,
                     end: Optional[str] = None, limit: int = 200) -> list[dict]:
        ref = self.ref_date
        sql = "SELECT * FROM alerts WHERE severity_rank >= ?"
        params: list = [Severity.parse(min_severity).rank]
        if (s := parse_time_arg(start, ref)):
            sql += " AND ts >= ?"; params.append(s)
        if (e := parse_time_arg(end, ref)):
            sql += " AND ts <= ?"; params.append(e)
        sql += " ORDER BY ts LIMIT ?"; params.append(limit)
        rows = [dict(r) for r in self.conn.execute(sql, params)]
        for r in rows:
            r["reasons"] = json.loads(r["reasons"] or "[]")
        return rows

    def logs(self, limit: int = 1000) -> list[dict]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM event_log ORDER BY ts, id LIMIT ?", (limit,))]

    def entity_stats(self, object_type: Optional[str] = None) -> list[dict]:
        sql = ("SELECT entity_key, MAX(label) AS label, object_type, COUNT(*) AS sightings, MIN(ts) AS first_seen, "
               "MAX(ts) AS last_seen, GROUP_CONCAT(DISTINCT zone) AS zones, "
               "SUM(action = 'entering') AS entering_frames, SUM(action = 'exiting') AS exiting_frames, "
               "AVG(confidence) AS avg_confidence FROM detections")
        params: list = []
        if object_type:
            sql += " WHERE object_type = ?"; params.append(object_type)
        sql += " GROUP BY entity_key ORDER BY sightings DESC"
        return [dict(r) for r in self.conn.execute(sql, params)]

    def find_entities(self, object_query: str) -> list[dict]:
        filters = parse_query_terms(object_query)
        stats = self.entity_stats()
        if not filters:
            terms = [t for t in re.findall(r"[a-z0-9]+", object_query.lower()) if len(t) > 2]
            return [s for s in stats if any(t in (s["label"] or "").lower() for t in terms)]
        keys = {r[0] for r in self.conn.execute(
            "SELECT DISTINCT entity_key FROM detections WHERE " + " AND ".join(f"LOWER({k}) = LOWER(?)" for k in filters),
            list(filters.values()))}
        return [s for s in stats if s["entity_key"] in keys]

    def object_counts(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute(
            "SELECT object_type, subtype, COUNT(*) AS detections, COUNT(DISTINCT entity_key) AS distinct_entities "
            "FROM detections GROUP BY object_type, subtype ORDER BY detections DESC")]

    def stats(self) -> dict:
        one = lambda q: self.conn.execute(q).fetchone()[0]  # noqa: E731
        return {
            "frames": one("SELECT COUNT(*) FROM frames"),
            "detections": one("SELECT COUNT(*) FROM detections"),
            "alerts": one("SELECT COUNT(*) FROM alerts"),
            "first_ts": one("SELECT MIN(ts) FROM frames"),
            "last_ts": one("SELECT MAX(ts) FROM frames"),
            "zones": [r[0] for r in self.conn.execute("SELECT DISTINCT zone FROM frames WHERE zone IS NOT NULL")],
        }


def _fts_query(text: str) -> str:
    """Turn free text into a safe FTS5 query: every token must match (prefix match)."""
    tokens = re.findall(r"[A-Za-z0-9]+", text)
    return " AND ".join(f'"{t}"*' for t in tokens)


def iter_frames_text(rows: Iterable[dict]) -> Iterable[str]:
    for r in rows:
        labels = ", ".join(sorted({d["label"] for d in r.get("detections", [])})) or "-"
        yield f"[{r['ts'][11:16]}] frame {r['frame_id']:>5} @ {r['zone']:<15} {r['description']}  => {labels}"
