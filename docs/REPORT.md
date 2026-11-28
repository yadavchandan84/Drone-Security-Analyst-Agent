# Drone Security Analyst Agent: Report

> Draft for the PDF submission. Fill in the items marked **[TODO]**, then export, for example with
> VS Code "Markdown PDF" or `pandoc docs/REPORT.md -o report.pdf`.

**Candidate:** [TODO name] · **Repository:** https://github.com/yadavchandan84/Drone-Security-Analyst-Agent (private) · **Live demo:** https://drone-security-analyst-agent-nqzcqh5do3w6wgh4wcdk6y.streamlit.app/ · **Demo videos:** [TODO Drive links]

## 1. Summary
I built a working prototype of a security analyst agent for a docked patrol drone. It processes a
time-ordered stream of telemetry and video frames. Frames are described in text, either simulated
or by a VLM. Each frame is turned into structured detections, and entities are re-identified
across the day. The prototype raises explained real-time alerts from predefined rules, indexes
every frame in SQLite with full-text search, and answers questions through a LangChain
tool-calling agent, with an offline fallback that needs no API key. Both bonus items are
implemented: a one-sentence video summary and follow-up Q&A.

The required sample outputs are produced exactly:

```
LOG    Blue Ford F150 spotted at garage, 12:00 (parked).
ALERT  [CRITICAL] Person loitering at main gate, 00:01.
QUERY  show all truck events  ->  6 frames (08:15, 08:17, 10:05, 11:50, 12:00, 15:05)
```

## 2. Approach
1. **Spec first** ([FEATURE_SPEC.md](FEATURE_SPEC.md)): defined owner value and four requirements with acceptance criteria. These became the test cases.
2. **Architecture** ([ARCHITECTURE.md](ARCHITECTURE.md)): a streaming pipeline (fuse → describe → detect → track → alert → index) with a query and agent layer on top of the index. I asked the AI assistant for alternatives at each layer and recorded the trade-offs (section 5 of that document).
3. **Scenario design**: a hand-written 24-hour day at "Sunrise Villa" with 32 frames and 33 telemetry samples. Each rule fires at a known time, and some events are included that must *not* alert (owner's car, daytime delivery). This made the scenario both the demo and the regression test.
4. **Build in vertical slices**: detector → rules → index → agent, each with tests, then the CLI, benchmark and docs.
5. **Tune against failures**: running the scenario showed real bugs, which I fixed and covered with tests (section 6.3).

## 3. Assumptions
- **Input**: as the assignment allows, video frames are simulated as text descriptions ("Frame 1: Blue truck at gate") and telemetry as structured samples ("Time: 00:01, Location: Gate"). Both a JSON format and the assignment's plain-text format are supported. Real images can be captioned with `scripts/caption_images.py`.
- **Camera location = drone location**: the zone in the latest telemetry is where the camera is looking. Telemetry older than 5 minutes is ignored, and the zone is then taken from the frame text.
- **Property model**: 7 named zones (Dock, Main Gate, Driveway, Garage, Front Door, Back Yard, Perimeter Fence), with the fence as a restricted zone. Night is 22:00–05:00. The owner's White Tesla Model 3 is a known vehicle. All of this is in `AgentConfig` and can be loaded from JSON.
- **Identity**: vehicles are identified by colour + make + model (or colour + type), and people by clothing. This is weaker than visual re-ID but works on text, and plates or faces are out of scope for privacy.
- **Dataset**: no public dataset matches "one property, one day, with telemetry", so I wrote the scenario myself and generate random feeds for scale tests.

## 4. Tool and configuration choices
| Choice | Reason |
|---|---|
| **Python 3.11** | Ecosystem for VLMs (Transformers), LangChain and SQLite. |
| **VLM: BLIP for local captions, GPT-4o-mini for security captions** | The pipeline needs *text descriptions* of frames. **BLIP** is a captioning model that generates text, so it fits this pipeline. **CLIP** only scores image–text similarity, so it can rank "is this a truck?" but cannot describe a scene by itself. CLIP would suit zero-shot tagging or semantic frame search, which I listed as future work. BLIP-base captions are generic ("a man standing in front of a gate"), so I added a GPT-4o-mini describer with a security-specific prompt asking for colour, make, clothing and activity. Both sit behind one `describe(frame)` interface. |
| **Text detector instead of an LLM per frame** | Under 1 ms per frame, deterministic and unit-tested. Alerts must not depend on network latency or LLM variability. |
| **Rule engine with merge + escalate + cooldown** | Explainable alerts. Combined risk (loitering *at night*) escalates. Cooldowns prevent alert storms when one person appears in 4 consecutive frames. |
| **SQLite + FTS5 index** | No server, one file per drone, B-tree indexes for time, object, zone and entity, plus FTS5 full-text search. Indexed queries run in 1–40 ms at 100k frames. |
| **LangChain-core tool calling, custom loop** | The agent is a ReAct-style loop: the model picks tools, the tools read the index, and the results go back to the model. Writing the loop directly on `bind_tools` kept it short, traceable (`--trace`) and testable with a scripted fake model. It also avoided churn in LangChain's prebuilt agent APIs. Providers: OpenAI (default `gpt-4o-mini`), Gemini, Ollama. |
| **Offline router** | The whole system, including Q&A, runs with no API key, which makes the demo reproducible and the tests deterministic. |

## 5. Agent design and context management
- **Tools**: `search_frames`, `get_alerts`, `entity_history`, `list_objects`, `video_summary`, `recommend_actions`. Each returns bounded JSON.
- **Context**: the LLM never sees the raw log. Each turn it gets a system prompt, a **bounded snapshot** of the running `SecurityContext` (frame count, alerts by severity, the 10 most active entities, the 5 latest alerts), the **last 6 conversation turns**, and tool results capped at 6,000 characters. The snapshot is about 2.4 KB at 30 frames and at 100,000 frames.
- **Reasoning across the video**: the `SecurityContext` keeps per-entity state for the whole day. That is how the agent knows the F150's second entry is a *repeat*, that the SUV has been idling for 5 minutes, and that the person at the gate at 22:52 was first seen in the back yard at 03:41.
- **Grounding**: the system prompt requires a tool call before stating facts, and the summary is generated from the index, not by the LLM, so it cannot invent events.
- **Follow-ups**: history is passed to the LLM. In offline mode, pronouns ("it", "that vehicle") resolve to the previous subject.

## 6. Results

### 6.1 Live processing (excerpt of `python -m drone_agent run`)
```
LOG  Person in dark hoodie spotted at main gate, 00:01 (loitering).
  !! ALERT [CRITICAL] Person loitering at main gate, 00:01.
       why: subject: person in dark hoodie; loitering behaviour described in frame; person present during night hours
       recommended: Hold the drone over main gate, switch on spotlight and speaker warning; notify the owner.
LOG  Person spotted at perimeter fence, 03:40 (climbing).
  !! ALERT [CRITICAL] Person climbing at perimeter fence, 03:40.
       why: suspicious cues: climbing; Perimeter Fence is a restricted zone; person present during night hours
LOG  Blue Ford F150 spotted at main gate, 11:50 (entering).
  !! ALERT [MEDIUM] Blue Ford F150 entered twice today (08:15, 11:50).
LOG  Blue Ford F150 spotted at garage, 12:00 (parked).
  !! ALERT [MEDIUM] Drone altitude 135 m exceeds 120 m limit, 14:00.
  !! ALERT [MEDIUM] Drone battery low (18%) at driveway, 21:30.
  !! ALERT [CRITICAL] Black SUV with no plates at main gate, 22:45.
  !! ALERT [HIGH] Black SUV loitering at main gate for 5 min, 22:50.
  !! ALERT [HIGH] Person detected at main gate during night hours, 22:52.
       why: subject: person in black jacket; person present during night hours; seen 2 times today, first at 03:41 (back yard)
  !! ALERT [LOW] Possible person at garage (low confidence), 23:30.
       recommended: Schedule a low-altitude re-inspection pass of garage.
```
No alerts were raised for the owner's Tesla, the 09:30 delivery, the 13:25 visitor, or the animals.

### 6.2 Summary and agent answers
- **One-sentence summary**: "Between 00:00 and 23:30 the drone indexed 32 frames across 6 zones, tracking 5 distinct vehicles (the Blue Ford F150 entered 2 times), 6 distinct people, and raised 10 alerts, the most serious being "Person loitering at main gate, 00:01" (CRITICAL)."
- *What objects were in the video?* → counts by type and the 14 distinct entities with sighting times.
- *How many times did the blue Ford F150 enter today?* → "Blue Ford F150 entered 2 time(s) (08:15, 11:50)." *When was it last seen?* → "… last seen at 15:05 at Main Gate (exiting)."
- *Any alerts at night?* → the 7 night alerts with recommendations.
- **[TODO]** Paste 2–3 answers from the LLM mode (`OPENAI_API_KEY` set) and compare them with the offline answers.

### 6.3 Problems found and fixed
| Symptom | Cause | Fix |
|---|---|---|
| "man in orange vest" made the F150 orange | colour search looked at the whole sentence | split into clauses; colour must be within 3 tokens before the object noun |
| Fence climber and blurry garage figure were "the same person" | both had the key `person:unknown` | no "seen before" reasoning for generic keys |
| Parked daytime vehicles would trigger loitering | dwell rule applied to all vehicles | vehicle dwell counts only at night and for unknown vehicles |
| 4 consecutive hoodie frames → 4 alerts | no deduplication | per-(rule, entity, zone) 10-minute cooldown |
| Night queries returned nothing | 22:00 → 05:00 window wraps midnight | split into two ranges in the tool layer |

### 6.4 Scalability
100,000 frames were ingested in 12.9 s (about 7.7k frames/s) into a 46 MB database. Indexed queries
take 0.5–40 ms. Memory holds 72 entity states. See [TESTING.md](TESTING.md). **[TODO]** Reference
the scalability video.

## 7. Testing
68 pytest cases cover the detector, rules (including night-window edges, dwell, cooldown, config,
emergencies such as fire and fence climbing, and drone safety), the index, input formats, and
the agent, including the LangChain tool loop driven by a scripted fake model. The full catalogue
is in [TESTING.md](TESTING.md).

## 8. How AI tools helped
**[TODO: rewrite in your own words and add your own experience, including what was new to you,
e.g. LangChain, FTS5 or VLMs, since the evaluation considers the learning approach.]**

- **Kiro (AI coding agent, Claude model)** was used throughout:
  - *Requirements*: read the assignment PDF and mapped every requirement and assessment metric to a component, which became the checklist for the README and tests.
  - *Architecture*: proposed the streaming pipeline and listed alternatives for each layer (LLM-per-frame vs a text parser, vector DB vs SQLite, prebuilt vs hand-written agent loop). I chose based on latency, testability and setup cost.
  - *Generated components*: the detector vocabulary and regex tables, the first rule set, the SQLite/FTS5 schema, the LangChain tool loop, and the test suite were all AI-generated first drafts. My changes: clause splitting and colour proximity in the detector, the escalation and cooldown policy, restricting vehicle loitering to night, and the "generic entity" re-ID guard.
  - *Learning FTS5*: the assistant explained contentless FTS5 tables and prefix queries, and how to combine FTS results with structured filters through `rowid IN (...)`.
  - *QA*: the assistant proposed boundary cases (21:59/22:00/04:59/05:00) and the scripted fake chat model for testing the agent loop without an API key.
- **Impact**: [TODO: estimate, e.g. "about 1 day of work instead of about 4"]. The largest time savings were boilerplate (CLI, schema, docs) and test generation. Human judgement was still needed for rule semantics (which events should *not* alert) and for checking the outputs.

## 9. Limitations and future work
- **Better perception**: use a stronger VLM (GPT-4o, Qwen2-VL, Florence-2) with structured JSON output instead of regex parsing of captions, and run it on the edge to save bandwidth.
- **Semantic search**: add CLIP or text embeddings (pgvector or Chroma) next to the SQL index, so queries like "someone acting nervous" work while exact time and attribute filters are kept.
- **Visual re-identification** and licence-plate OCR (with privacy controls) instead of attribute keys.
- **Video summarisation with an LLM**: per-hour summaries, rolled up into a daily report (hierarchical summarisation).
- **Adaptive rules**: learn normal patterns per zone and hour (for example, deliveries at 09:00–11:00) and flag anomalies, not only fixed thresholds.
- **Closed loop with the drone**: map recommendations ("hold over main gate", "re-inspection pass") to actual mission commands through the dock API.
- **Production plumbing**: an MQTT/Kafka ingest, alert routing with acknowledgement, a web dashboard, and Postgres.

## 10. Videos
**[TODO]** links (view access enabled):
1. Processing the day: live logs and alerts (`run --realtime`)
2. Frame index queries (`query`) and the summary
3. Agent Q&A with follow-ups, offline and LLM mode (`chat --trace`)
4. Scalability test (`scripts/benchmark.py --frames 100000`) and the test suite
