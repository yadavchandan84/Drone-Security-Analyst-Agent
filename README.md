# Drone Security Analyst Agent

Prototype of an AI agent for a docked drone that patrols one property every day. It ingests drone
telemetry and video frames, turns each frame into structured detections, keeps a running memory of
who and what was seen, raises real-time security and safety alerts, indexes every frame in a
queryable database, and answers follow-up questions in natural language.

**Live demo:** https://drone-security-analyst-agent-nqzcqh5do3w6wgh4wcdk6y.streamlit.app/ ·
**Documentation:** https://drone-security-analyst-agent-nqzcqh5do3w6wgh4wcdk6y.streamlit.app/Documentation

```
LOG    Blue Ford F150 spotted at garage, 12:00 (parked).
ALERT  [CRITICAL] Person loitering at main gate, 00:01.
       why: subject: person in dark hoodie; loitering behaviour described in frame; person present during night hours
       recommended: Hold the drone over main gate, switch on spotlight and speaker warning; notify the owner.
QUERY  show all truck events  ->  6 matching frames (08:15 ... 15:05)
ASK    How many times did the blue Ford F150 enter today?  ->  Blue Ford F150 entered 2 time(s) (08:15, 11:50).
```

| Document | Contents |
|---|---|
| [docs/FEATURE_SPEC.md](docs/FEATURE_SPEC.md) | Value to property owners and key requirements |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Architecture, data-flow and sequence diagrams, design decisions |
| [docs/TESTING.md](docs/TESTING.md) | Test strategy, test-case catalogue, scalability results |
| [docs/REPORT.md](docs/REPORT.md) | Report draft (export to PDF for submission) |
| [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md) | Commands and talking points for the demo video |

## Features

- **Telemetry + video ingestion**: one time-ordered stream; each frame is fused with the latest telemetry sample (zone, GPS, altitude, battery). Stale telemetry is ignored and the zone falls back to the frame text.
- **Frame description (VLM layer)**: simulated text descriptions by default; pluggable BLIP (local, Hugging Face) or GPT-4o-mini vision (LangChain) captioners for real images or video.
- **Object and event detection**: extracts vehicles (colour, make, model, type), people (clothing, group size), animals, packages and hazards (fire, smoke), plus actions (entering, loitering, climbing, ...) and suspicious cues (no plates, masked, weapon). Hedged captions ("possibly", "blurry") get low confidence.
- **Re-identification and context**: entities such as `vehicle:blue:ford:f150` are tracked across the day: sightings, entries, zones, dwell time.
- **Real-time alerts** from 8 frame rules and 4 drone-safety rules. Each alert has a severity, the reasons, and a recommended action. Rules that fire together escalate severity, and a cooldown stops duplicate alerts.
- **Frame-by-frame index** (SQLite + FTS5): query by time window (including windows that wrap midnight), object, zone, entity, or free text.
- **Agent Q&A (bonus)**: LangChain tool-calling agent (OpenAI / Gemini / Ollama) with an offline fallback that uses the same tools, so everything runs without an API key. Follow-up questions ("When was it last seen?") resolve against the previous subject.
- **Video summarisation (bonus)**: a one-sentence summary of the day, plus a detailed version with alerts, activity per part of the day, and recommended actions.
- **Scalability test**: 100,000 frames ingested in about 13 s, and queries run in 1–40 ms.

## Setup

Requires Python 3.10+ (developed on 3.11, Windows). SQLite FTS5 ships with standard Python builds.

```powershell
git clone <your-private-repo-url> drone-security-agent
cd drone-security-agent
python -m venv .venv
.\.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python -m pytest -q                  # 68 tests, ~1 s
```

Optional:

```powershell
# LLM-backed agent (otherwise the offline analyst is used automatically)
$env:OPENAI_API_KEY = "sk-..."       # or GOOGLE_API_KEY + pip install langchain-google-genai
# Real-image captioning with BLIP / frame extraction from video
pip install -r requirements-vlm.txt
```

| Env var | Default | Purpose |
|---|---|---|
| `DRONE_AGENT_LLM` | `auto` | `auto`, `openai`, `google`, `ollama`, `none` |
| `OPENAI_MODEL` | `gpt-4o-mini` | chat model for the agent |
| `OPENAI_VISION_MODEL` | `gpt-4o-mini` | model for `--vlm openai` |
| `DRONE_AGENT_DB` | `data/security_index.db` | index location |

## Running

```powershell
# 1. Process the built-in 24-hour scenario (prints logs + alerts live, builds the index)
python -m drone_agent run
python -m drone_agent run --realtime --speed 1200     # replay like a live feed

# Other inputs
python -m drone_agent run --feed data/sample_feed.txt  # assignment text format: "Time: 00:01, Location: Gate" / "Frame 1: ..."
python -m drone_agent simulate --out data/scenario_day.json   # export the scenario as JSON, edit it, then --feed it

# 2. Query the frame index
python -m drone_agent query --object truck
python -m drone_agent query --object person --from 22:00 --to 05:00
python -m drone_agent query --zone "Main Gate" --from 22:00
python -m drone_agent query --text hoodie
python -m drone_agent alerts --min-severity HIGH

# 3. Summary and agent
python -m drone_agent summary --detailed
python -m drone_agent ask "What objects were in the video?" --trace
python -m drone_agent chat                    # interactive; follow-ups keep context

# 4. Scalability test
python scripts/benchmark.py --frames 100000

# 5. Real images / video through a VLM (optional deps)
python scripts/caption_images.py --images path\to\frames --vlm blip --zone "Main Gate" --out data/vlm_feed.json
python -m drone_agent run --feed data/vlm_feed.json
```

The global `--db` option goes before the sub-command: `python -m drone_agent --db data/other.db run`.

## Web dashboard (Streamlit)

```powershell
streamlit run app.py        # http://localhost:8501
```

The dashboard has six tabs: logs and real-time alerts (with an optional live replay), frame index search,
alerts with the summary and recommended actions, chat with the agent (shows the tool trace), a scalability
benchmark, and an About tab with the scenario timeline. You can process the built-in scenario, the sample
text feed, or your own pasted or uploaded feed.

**Deploying on Streamlit Community Cloud:** go to share.streamlit.io → Create app → pick this repo, branch
`main`, main file `app.py` → Deploy. Private repos work once your GitHub account is authorised. For LLM mode,
add `OPENAI_API_KEY = "sk-..."` under the app's Settings → Secrets. Without it, the offline analyst is used.

## Project layout

```
drone_agent/
  models.py          Telemetry, Frame, Detection, Observation, Alert, Severity
  config.py          AgentConfig: zones, night hours, thresholds, known vehicles (JSON-loadable)
  simulator.py       24h scenario, random large feeds, text-feed parser, JSON I/O
  perception/
    vlm.py           FrameDescriber: Simulated | BLIP | OpenAI vision
    detector.py      description -> Detection (AI-generated, hand-tuned)
  context.py         SecurityContext: entity re-identification, visits, dwell, cooldowns, snapshot
  rules.py           alert rules + RuleEngine (merge, escalate, cooldown) + telemetry rules
  pipeline.py        SecurityPipeline: fuse -> describe -> detect -> track -> alert -> index
  indexing.py        FrameIndex: SQLite schema, FTS5, structured and free-text queries
  tools.py           AnalystTools: agent tools (also exposed as LangChain StructuredTools)
  agent.py           SecurityAnalystAgent: LangChain tool loop + offline router, bounded memory
  summary.py         one-sentence / detailed summary, recommendations
  llm.py             chat-model factory (OpenAI / Gemini / Ollama / none)
  cli.py             command line interface
scripts/benchmark.py       scalability test
scripts/caption_images.py  VLM captioning of real images / video into a feed
tests/                     pytest suite (detector, rules, indexing, agent)
data/sample_feed.txt       feed in the assignment's text format
docs/                      spec, architecture, testing, report, demo script
```

## Design decisions (short version; details in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md))

1. **Text is the interface between vision and reasoning.** Every source (simulated text, BLIP, GPT-4o) produces a description, and everything downstream works on that text. This matches the assignment's simulated frames and lets the VLM be swapped without touching rules, index or agent.
2. **Deterministic detection and rules, LLM only for conversation.** Alerts must be fast, explainable and testable, so they never wait on an LLM call. The LLM answers questions through tools that read the index, so its answers are grounded in indexed data.
3. **SQLite + FTS5 for the index.** No server, ships with Python, indexed queries stay in milliseconds at 100k frames, and the schema maps directly to Postgres or Elasticsearch later.
4. **Bounded context.** Per-entity aggregates live in memory, history lives in the database, and the LLM sees only a fixed-size snapshot, the last 6 turns, and tool results capped at 6,000 characters each. Prompt size does not grow with video length.
5. **Every alert explains itself**: severity, which rules fired, why, the entity's history ("seen 2 times today, first at 03:41"), and a recommended drone or guard action.

## AI tools used

This project was built with **Kiro** (AI coding agent, Claude model) in the IDE. See
[docs/REPORT.md §8](docs/REPORT.md) for what was generated and what was changed by hand. In short:

- Kiro proposed the architecture from the assignment text. I checked it against the requirements and assessment metrics.
- Kiro generated the detector vocabulary and regexes and the first rule set. These were then tuned by running the scenario and the tests (for example, clothing colours were being assigned to vehicles, and generic "person" entities were wrongly re-identified).
- Kiro wrote the test suite and benchmark, which caught bugs (for example, a mutable message list in the fake-LLM test).
- Kiro helped learn SQLite FTS5 (contentless tables, prefix queries) for the indexing part.
