"""Scalability test: throughput of the pipeline and latency of index queries.

    python scripts/benchmark.py --frames 100000
"""
from __future__ import annotations

import argparse
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from drone_agent import FrameIndex, SecurityPipeline  # noqa: E402
from drone_agent.agent import SecurityAnalystAgent  # noqa: E402
from drone_agent.simulator import random_scenario  # noqa: E402


def timed(fn, repeat=5):
    samples = []
    for _ in range(repeat):
        t0 = time.perf_counter()
        out = fn()
        samples.append((time.perf_counter() - t0) * 1000)
    return statistics.median(samples), out


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames", type=int, default=50000)
    ap.add_argument("--db", default="data/benchmark.db")
    args = ap.parse_args()

    index = FrameIndex(args.db, reset=True)
    pipe = SecurityPipeline(index)
    t0 = time.perf_counter()
    pipe.run(random_scenario(args.frames, seed=1), collect=False)
    elapsed = time.perf_counter() - t0
    st = index.stats()
    db_mb = Path(args.db).stat().st_size / 1e6
    print(f"Ingested {st['frames']:,} frames, {st['detections']:,} detections, {st['alerts']:,} alerts "
          f"in {elapsed:.1f}s -> {st['frames'] / elapsed:,.0f} frames/s  (DB {db_mb:.1f} MB)")
    print(f"Distinct tracked entities in memory: {len(pipe.context.entities)}")

    agent = SecurityAnalystAgent(index, snapshot=pipe.context.snapshot)
    queries = {
        "object=truck (first 100)": lambda: index.query_frames(object_query="truck", limit=100),
        "time 13:00-13:30": lambda: index.query_frames(start="13:00", end="13:30", limit=1000),
        "zone=Main Gate + person": lambda: index.query_frames(object_query="person", zone="Main Gate", limit=100),
        "full-text 'hoodie'": lambda: index.query_frames(text="hoodie", limit=100),
        "alerts >= HIGH": lambda: index.query_alerts(min_severity="HIGH", limit=100),
        "entity stats (group by)": lambda: index.entity_stats(),
        "agent: 'what objects were in the video?'": lambda: agent.ask("What objects were in the video?"),
    }
    print("\nQuery latency (median of 5):")
    for name, fn in queries.items():
        ms, _ = timed(fn)
        print(f"  {name:<42} {ms:8.1f} ms")
    print(f"\nLLM context snapshot size: {len(pipe.context.snapshot())} chars (independent of frame count)")
    index.close()


if __name__ == "__main__":
    main()
