# Architecture

Diagrams use Mermaid, which GitHub renders inline. To export images for the report, paste them into
https://mermaid.live.

## 1. System overview

```mermaid
flowchart LR
    subgraph Drone["Docked drone"]
        T[Telemetry<br/>GPS, altitude, battery, zone]
        V[Video frames]
    end
    subgraph Perception
        VLM["FrameDescriber<br/>Simulated | BLIP | GPT-4o-mini"]
        DET["Detector<br/>text → Detections"]
    end
    subgraph Core["SecurityPipeline (streaming)"]
        FUSE[Fuse frame + latest telemetry]
        CTX["SecurityContext<br/>re-ID, visits, dwell, cooldowns"]
        RULES["RuleEngine<br/>frame + telemetry rules"]
    end
    subgraph Storage["FrameIndex (SQLite)"]
        F[(frames)]
        D[(detections)]
        A[(alerts)]
        L[(event_log)]
        FTS[(frames_fts<br/>FTS5)]
    end
    subgraph Agent["Analyst agent"]
        TOOLS["AnalystTools<br/>search_frames, get_alerts,<br/>entity_history, list_objects,<br/>video_summary, recommend_actions"]
        LLM["LangChain tool loop<br/>OpenAI / Gemini / Ollama"]
        OFF[Offline intent router]
    end
    OUT1[/Live logs/]
    OUT2[/Alerts + recommendations/]
    USER((Owner / guard))

    T --> FUSE
    V --> VLM --> FUSE --> DET --> CTX --> RULES
    RULES --> OUT2 --> USER
    CTX --> OUT1
    FUSE --> F & FTS
    DET --> D
    RULES --> A
    CTX --> L
    USER -- question --> LLM & OFF
    LLM & OFF --> TOOLS --> Storage
    CTX -. bounded snapshot .-> LLM
```

## 2. Per-frame processing flow

```mermaid
flowchart TD
    S([feed item]) --> K{Telemetry?}
    K -- yes --> TR[Telemetry rules:<br/>battery, altitude, geofence] --> STORE1[remember as latest telemetry]
    K -- no, frame --> DESC{has description?}
    DESC -- no --> VLM[VLM caption] --> FUS
    DESC -- yes --> FUS[Fuse with latest telemetry<br/>stale > 5 min → zone from text]
    FUS --> IDX[Index frame + FTS]
    IDX --> DET[Detect objects, actions, cues, confidence]
    DET --> LOOP{for each detection}
    LOOP --> UPD[Update entity state:<br/>sightings, entries, dwell]
    UPD --> LOG[Log line → index]
    LOG --> EVAL[Run all rules]
    EVAL --> CD{hits not in cooldown?}
    CD -- none --> LOOP
    CD -- yes --> MERGE[Primary = most severe hit<br/>≥2 MEDIUM+ hits → escalate one level<br/>add reasons + entity history]
    MERGE --> ALERT[Emit alert → console/callback + index] --> LOOP
```

## 3. Agent question answering (LLM mode)

```mermaid
sequenceDiagram
    participant U as Owner
    participant A as SecurityAnalystAgent
    participant M as Chat model (LangChain)
    participant T as AnalystTools
    participant DB as FrameIndex (SQLite)
    U->>A: "How many times did the blue Ford F150 enter?"
    A->>M: system prompt + context snapshot + last 6 turns + question, tools bound
    M-->>A: tool_call entity_history(object="blue ford f150")
    A->>T: entity_history(...)
    T->>DB: parse "blue ford f150" into vehicle/blue/Ford/F150, then SQL on detections
    DB-->>T: sightings, entries, timeline
    T-->>A: JSON (≤ 6,000 chars)
    A->>M: ToolMessage(result)
    M-->>A: "It entered twice, at 08:15 and 11:50."
    A-->>U: answer (+ stored in bounded history)
```

Without an API key, the offline router maps the question to the same tools by intent (summary,
alerts, inventory, entity history, search). It parses time windows ("at night", "after 22:00") and
resolves pronouns ("it") to the previous subject.

## 4. Index schema

```mermaid
erDiagram
    frames ||--o{ detections : contains
    frames ||--o| alerts : triggers
    frames ||--o{ event_log : logs
    frames {
        int frame_id PK
        text ts "ISO, indexed"
        text zone "indexed (zone, ts)"
        real lat
        real lon
        real altitude_m
        real battery_pct
        text description "FTS5 indexed"
        text source
        text image_path
    }
    detections {
        int id PK
        int frame_id FK
        text ts
        text object_type "indexed (type, ts)"
        text subtype "indexed"
        text color
        text make
        text model
        text action
        text clothing
        text entity_key "indexed (entity, ts)"
        real confidence
        text suspicious
    }
    alerts {
        int id PK
        text ts
        text severity
        int severity_rank
        text rule_ids
        text message
        text recommendation
        text reasons "JSON"
    }
```

The same detector that parses frames also parses queries. `"trucks"` becomes
`object_type=vehicle AND subtype=truck`, and `"blue ford"` becomes `color=blue AND make=Ford`.
A term the detector cannot parse ("hoodie", "doorbell") falls back to FTS5 full-text search.

## 5. Design decisions and alternatives considered

| Decision | Chosen | Alternatives | Why |
|---|---|---|---|
| Vision–reasoning interface | Natural-language description per frame | Raw detector boxes (YOLO); embeddings only | Matches the simulated input, works with any captioner (BLIP, GPT-4o, Florence), and stays readable in logs and search. Boxes do not carry activity ("loitering") and embeddings are not explainable. |
| Detection from text | Vocabulary + regex parser (AI-generated, tuned) | Ask an LLM for JSON per frame | Under 1 ms per frame, deterministic, unit-testable, no cost. The LLM is kept for the conversation, where its flexibility is useful. An LLM extractor could replace `detect()` behind the same signature. |
| Alert logic | Pure-function rules + merge/escalate/cooldown | LLM judges each frame | Real-time alerts need to be predictable and auditable. Escalation captures combined risk, such as loitering at night. |
| Index | SQLite + FTS5 | Postgres, Elasticsearch, vector DB (Chroma) | Zero setup, single file per drone, indexed queries in milliseconds at 100k frames (see TESTING.md). A vector DB adds semantic search but loses exact time and attribute filters, so it is listed as future work alongside the SQL index. |
| Agent | LangChain-core tool calling, hand-written loop (≤ 5 rounds) | LangGraph / `create_agent` prebuilt | A small, explicit loop is stable across LangChain releases, easy to trace (`--trace`), and testable with a scripted fake model. |
| Context management | Bounded snapshot + last 6 turns + capped tool output; history in the database | Put the whole log into the prompt | Prompt size stays flat (about 2.4 KB snapshot) for any video length, and answers come from tool results. |
| Offline fallback | Rule-based intent router over the same tools | Require an API key | Reviewers can run everything without a key, and tests are deterministic. |
| Entity re-ID | Attribute key (colour, make, model / clothing) | Visual re-ID embeddings | Works on text descriptions. Generic keys (`person:unknown`) are not treated as re-identified, to avoid false "seen before" claims. |

## 6. Scaling path (beyond the prototype)
- Ingest: replace the in-process iterator with a message queue (MQTT/Kafka) per drone. The pipeline is already incremental.
- Perception: run the VLM on the edge or on a GPU worker pool and only send descriptions upstream.
- Storage: one SQLite file per drone per day, or Postgres with `tsvector` plus pgvector for semantic search.
- Alerts: route by severity to push, SMS or a guard console, with acknowledgement tracking.
