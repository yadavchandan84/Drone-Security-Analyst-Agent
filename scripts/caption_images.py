"""Caption real images/video frames with a VLM and write a feed the pipeline can run.

    # images in a folder (sorted by name), one frame every --interval seconds from --start
    python scripts/caption_images.py --images path/to/frames --vlm blip --zone "Main Gate" --out data/vlm_feed.json
    # or sample a video file with OpenCV (pip install opencv-python)
    python scripts/caption_images.py --video clip.mp4 --every 30 --vlm openai --out data/vlm_feed.json

    python -m drone_agent run --feed data/vlm_feed.json
"""
from __future__ import annotations

import argparse
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from drone_agent.config import DEFAULT_ZONES  # noqa: E402
from drone_agent.models import Frame, Telemetry  # noqa: E402
from drone_agent.perception.vlm import get_describer  # noqa: E402
from drone_agent.simulator import save_feed  # noqa: E402


def frames_from_video(video: str, every_n: int) -> list[Path]:
    import cv2  # type: ignore

    out_dir = Path(tempfile.mkdtemp(prefix="frames_"))
    cap, i, paths = cv2.VideoCapture(video), 0, []
    while True:
        ok, img = cap.read()
        if not ok:
            break
        if i % every_n == 0:
            p = out_dir / f"frame_{i:06d}.jpg"
            cv2.imwrite(str(p), img)
            paths.append(p)
        i += 1
    return paths


def main() -> None:
    ap = argparse.ArgumentParser()
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--images")
    src.add_argument("--video")
    ap.add_argument("--every", type=int, default=30, help="keep every Nth video frame")
    ap.add_argument("--vlm", default="blip", choices=["blip", "openai"])
    ap.add_argument("--zone", default="Main Gate")
    ap.add_argument("--start", default="2025-01-15T00:00:00")
    ap.add_argument("--interval", type=float, default=60, help="seconds between frames")
    ap.add_argument("--out", default="data/vlm_feed.json")
    args = ap.parse_args()

    paths = sorted(p for p in Path(args.images).iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png")) \
        if args.images else frames_from_video(args.video, args.every)
    zone = next(z for z in DEFAULT_ZONES if z.name == args.zone)
    describer = get_describer(args.vlm)
    t0 = datetime.fromisoformat(args.start)
    feed = []
    for i, p in enumerate(paths, start=1):
        ts = t0 + timedelta(seconds=i * args.interval)
        frame = Frame(i, ts, image_path=str(p), source=args.vlm)
        frame.description = describer.describe(frame)
        print(f"[{ts:%H:%M:%S}] {p.name}: {frame.description}")
        feed += [Telemetry(ts, zone.name, zone.lat, zone.lon, 35.0, 80.0), frame]
    save_feed(feed, args.out)
    print(f"\nWrote {len(paths)} captioned frames to {args.out}")


if __name__ == "__main__":
    main()
