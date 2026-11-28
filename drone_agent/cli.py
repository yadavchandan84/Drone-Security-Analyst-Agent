"""Command line interface.

  python -m drone_agent run      [--feed data/sample_feed.txt] [--realtime]
  python -m drone_agent query    --object truck | --from 22:00 --to 05:00 | --zone "Main Gate" | --text hoodie
  python -m drone_agent alerts   [--min-severity HIGH]
  python -m drone_agent summary  [--detailed]
  python -m drone_agent ask      "How many times did the blue Ford F150 enter?"
  python -m drone_agent chat
  python -m drone_agent simulate --out data/scenario_day.json
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .agent import SecurityAnalystAgent
from .config import AgentConfig
from .indexing import FrameIndex
from .llm import get_chat_model
from .models import Alert, Severity
from .perception.vlm import get_describer
from .pipeline import SecurityPipeline
from .simulator import default_scenario, load_feed, save_feed
from .summary import detailed_summary, summarize_one_sentence
from .tools import AnalystTools

DEFAULT_DB = os.getenv("DRONE_AGENT_DB", "data/security_index.db")
_COLORS = {"LOW": "\033[36m", "MEDIUM": "\033[33m", "HIGH": "\033[91m", "CRITICAL": "\033[41;97m"}
_RESET = "\033[0m"


def _color(sev: str, text: str) -> str:
    if not sys.stdout.isatty() or os.getenv("NO_COLOR"):
        return text
    return f"{_COLORS.get(sev, '')}{text}{_RESET}"


def _print_alert(a: Alert) -> None:
    print(_color(a.severity.value, f"  !! ALERT [{a.severity.value}] {a.message}"))
    print(f"       why: {'; '.join(a.reasons)}")
    print(f"       recommended: {a.recommendation}")


def cmd_run(args) -> None:
    config = AgentConfig.from_json(args.config) if args.config else AgentConfig()
    feed = load_feed(args.feed) if args.feed else default_scenario()
    index = FrameIndex(args.db, reset=not args.append)
    pipe = SecurityPipeline(index, config, describer=get_describer(args.vlm),
                            on_log=lambda m: print(f"LOG  {m}"), on_alert=_print_alert)
    print(f"== Processing {sum(1 for _ in feed)} feed items for {config.property_name} -> {args.db}\n")
    results = pipe.run(feed, realtime=args.realtime, speed=args.speed)
    print("\n== Run complete:", index.stats()["frames"], "frames indexed,",
          sum(len(r.alerts) for r in results), "frame alerts +",
          index.stats()["alerts"] - sum(len(r.alerts) for r in results), "telemetry alerts")
    print("\n== Summary\n" + summarize_one_sentence(index))
    index.close()


def _open_index(args) -> FrameIndex:
    if not Path(args.db).exists():
        sys.exit(f"No index at {args.db}. Run `python -m drone_agent run` first.")
    return FrameIndex(args.db)


def cmd_query(args) -> None:
    index = _open_index(args)
    # the tool layer handles windows that wrap midnight (e.g. --from 22:00 --to 05:00)
    res = AnalystTools(index).search_frames(args.object, args.zone, args.start, args.end, args.text, args.limit)
    for f in res["frames"]:
        print(f"[{f['time']}] frame {f['frame_id']:>5} @ {f['zone']:<15} {f['description']}"
              f"  => {', '.join(f['objects']) or '-'}")
    print(f"\n{res['count']} frame(s)")


def cmd_alerts(args) -> None:
    index = _open_index(args)
    for a in index.query_alerts(min_severity=args.min_severity):
        print(_color(a["severity"], f"{a['ts'][11:16]} [{a['severity']:<8}] {a['message']}"))
        print(f"       why: {'; '.join(a['reasons'])}\n       recommended: {a['recommendation']}")


def cmd_summary(args) -> None:
    index = _open_index(args)
    print(detailed_summary(index) if args.detailed else summarize_one_sentence(index))


def _make_agent(args) -> SecurityAnalystAgent:
    index = _open_index(args)
    llm = get_chat_model(args.llm)
    snapshot = lambda: detailed_summary(index)  # noqa: E731  bounded: alerts + per-part counts
    return SecurityAnalystAgent(index, llm=llm, snapshot=snapshot, property_name=AgentConfig().property_name)


def cmd_ask(args) -> None:
    agent = _make_agent(args)
    print(agent.ask(" ".join(args.question)))
    if args.trace:
        print("\n[tools used]", agent.trace)


def cmd_chat(args) -> None:
    agent = _make_agent(args)
    print(f"Security Analyst Agent ({agent.mode} mode). Type 'exit' to quit.")
    while True:
        try:
            q = input("\nyou> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if q.lower() in ("exit", "quit"):
            break
        if q:
            print("agent> " + agent.ask(q))
            if args.trace:
                print("   [tools]", agent.trace)


def cmd_simulate(args) -> None:
    save_feed(default_scenario(), args.out)
    print(f"Wrote default scenario to {args.out}")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="drone_agent", description="Drone Security Analyst Agent")
    p.add_argument("--db", default=DEFAULT_DB, help="SQLite index path")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="process a feed (default: built-in 24h scenario)")
    r.add_argument("--feed", help="feed file (.json from `simulate`, or .txt in 'Time:/Frame N:' format)")
    r.add_argument("--config", help="AgentConfig JSON")
    r.add_argument("--vlm", default="simulated", choices=["simulated", "blip", "openai"])
    r.add_argument("--realtime", action="store_true", help="replay with delays like a live feed")
    r.add_argument("--speed", type=float, default=600.0, help="simulated seconds per real second")
    r.add_argument("--append", action="store_true", help="keep the existing index")
    r.set_defaults(func=cmd_run)

    q = sub.add_parser("query", help="query the frame index")
    q.add_argument("--object", help="e.g. truck, 'blue ford', person, dog")
    q.add_argument("--zone")
    q.add_argument("--from", dest="start", help="HH:MM")
    q.add_argument("--to", dest="end", help="HH:MM")
    q.add_argument("--text", help="full-text search over descriptions")
    q.add_argument("--limit", type=int, default=100)
    q.set_defaults(func=cmd_query)

    a = sub.add_parser("alerts", help="list alerts")
    a.add_argument("--min-severity", default="LOW", choices=[s.value for s in Severity])
    a.set_defaults(func=cmd_alerts)

    s = sub.add_parser("summary", help="video summary")
    s.add_argument("--detailed", action="store_true")
    s.set_defaults(func=cmd_summary)

    for name, fn in (("ask", cmd_ask), ("chat", cmd_chat)):
        c = sub.add_parser(name, help="ask the analyst agent" if name == "ask" else "interactive Q&A")
        if name == "ask":
            c.add_argument("question", nargs="+")
        c.add_argument("--llm", default=None, help="auto|openai|google|ollama|none (default: $DRONE_AGENT_LLM or auto)")
        c.add_argument("--trace", action="store_true", help="show the tool calls the agent made")
        c.set_defaults(func=fn)

    sim = sub.add_parser("simulate", help="write the default scenario to JSON")
    sim.add_argument("--out", default="data/scenario_day.json")
    sim.set_defaults(func=cmd_simulate)
    return p


def main(argv=None) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    args.func(args)
