"""Streamlit dashboard for the Drone Security Analyst Agent.

    streamlit run app.py
"""
from __future__ import annotations

import os
import time
from pathlib import Path

import pandas as pd
import streamlit as st

from drone_agent import AgentConfig, FrameIndex, SecurityPipeline
from drone_agent.agent import SecurityAnalystAgent
from drone_agent.llm import get_chat_model
from drone_agent.models import Severity, Telemetry
from drone_agent.simulator import DEFAULT_TIMELINE, default_scenario, parse_text_feed, random_scenario
from drone_agent.summary import detailed_summary, recommendations, summarize_one_sentence
from drone_agent.tools import AnalystTools

ROOT = Path(__file__).parent
SEV_ICON = {"LOW": "🔵", "MEDIUM": "🟡", "HIGH": "🟠", "CRITICAL": "🔴"}

st.set_page_config(page_title="Drone Security Analyst Agent", page_icon="🛸", layout="wide")

# Streamlit Cloud secrets -> env, so the LangChain agent can pick up a key if one is configured
for key in ("OPENAI_API_KEY", "GOOGLE_API_KEY", "DRONE_AGENT_LLM", "OPENAI_MODEL"):
    try:
        if key in st.secrets and not os.getenv(key):
            os.environ[key] = str(st.secrets[key])
    except Exception:  # no secrets file locally
        pass


# ----------------------------------------------------------------- state
def process(feed, label: str, live_area=None, delay: float = 0.0) -> None:
    pipe = SecurityPipeline(FrameIndex(":memory:"), AgentConfig())
    logs, alerts = [], []
    pipe.on_log = lambda m: logs.append(m)
    pipe.on_alert = lambda a: alerts.append(a)
    for item in feed:
        if isinstance(item, Telemetry):
            pipe.process_telemetry(item)
        else:
            pipe.process_frame(item)
            if live_area is not None:
                with live_area.container():
                    st.caption(f"Frame {item.frame_id} · {item.timestamp:%H:%M} · {item.description}")
                    for a in alerts[-3:][::-1]:
                        st.write(f"{SEV_ICON.get(a.severity.value, '')} **[{a.severity.value}]** {a.message}")
                time.sleep(delay)
    pipe.index.commit()
    st.session_state.update(pipe=pipe, logs=logs, alerts=alerts, source=label, chat=[],
                            agent=_make_agent(pipe))


def _make_agent(pipe: SecurityPipeline) -> SecurityAnalystAgent:
    try:
        llm = get_chat_model()
    except Exception as exc:  # missing provider package etc. -> offline
        st.warning(f"LLM unavailable ({exc}); using the offline analyst.")
        llm = None
    return SecurityAnalystAgent(pipe.index, llm=llm, snapshot=pipe.context.snapshot,
                                property_name=pipe.config.property_name)


if "pipe" not in st.session_state:
    process(default_scenario(), "Built-in 24h scenario")

pipe: SecurityPipeline = st.session_state.pipe
index: FrameIndex = pipe.index
tools = AnalystTools(index)

# ----------------------------------------------------------------- sidebar
with st.sidebar:
    st.header("🛸 Feed")
    source = st.radio("Input", ["Built-in 24h scenario", "Sample text feed", "Paste / upload text feed"])
    text_feed = None
    if source == "Paste / upload text feed":
        up = st.file_uploader("Feed file (.txt)", type=["txt"])
        default_txt = "Time: 00:01, Location: Gate\nFrame 1: Person loitering at main gate\n" \
                      "Time: 12:00, Location: Garage\nFrame 2: Blue Ford F150 parked at garage\n"
        text_feed = up.read().decode("utf-8") if up else st.text_area("Feed text", default_txt, height=180)
    live = st.checkbox("Replay as live stream", value=False)
    if st.button("▶ Process feed", type="primary", use_container_width=True):
        if source == "Built-in 24h scenario":
            feed = default_scenario()
        elif source == "Sample text feed":
            feed = parse_text_feed((ROOT / "data" / "sample_feed.txt").read_text(encoding="utf-8"))
        else:
            feed = parse_text_feed(text_feed or "")
        st.session_state.live_request = (feed, source) if live else None
        if not live:
            process(feed, source)
            st.rerun()
    st.divider()
    st.caption(f"Loaded: **{st.session_state.source}**")
    st.caption(f"Agent mode: **{st.session_state.agent.mode}**"
               + ("" if st.session_state.agent.mode == "llm" else " (add OPENAI_API_KEY in secrets for LLM mode)"))

# ----------------------------------------------------------------- header
st.title("Drone Security Analyst Agent")
st.write(summarize_one_sentence(index))

if st.session_state.get("live_request"):
    feed, label = st.session_state.pop("live_request")
    st.subheader("📡 Live processing")
    process(feed, label, live_area=st.empty(), delay=0.35)
    st.rerun()

stats = index.stats()
c1, c2, c3, c4 = st.columns(4)
c1.metric("Frames indexed", stats["frames"])
c2.metric("Detections", stats["detections"])
c3.metric("Alerts", stats["alerts"])
c4.metric("Critical", sum(1 for a in index.query_alerts() if a["severity"] == "CRITICAL"))

tab_proc, tab_idx, tab_alerts, tab_agent, tab_scale, tab_about = st.tabs(
    ["📜 Logs & alerts", "🗂 Frame index", "🚨 Alerts & summary", "💬 Ask the agent", "📈 Scalability", "ℹ️ About"])

# ----------------------------------------------------------------- logs
with tab_proc:
    left, right = st.columns([1, 1])
    with left:
        st.subheader("Event log")
        st.dataframe(pd.DataFrame([{"time": l["ts"][11:16], "event": l["message"]} for l in index.logs()]),
                     hide_index=True, use_container_width=True, height=520)
    with right:
        st.subheader("Real-time alerts")
        for a in st.session_state.alerts:
            with st.container(border=True):
                st.markdown(f"{SEV_ICON.get(a.severity.value, '')} **[{a.severity.value}]** {a.message}")
                st.caption("Why: " + "; ".join(a.reasons))
                st.caption("Recommended: " + a.recommendation)
        if not st.session_state.alerts:
            st.info("No alerts.")

# ----------------------------------------------------------------- index
with tab_idx:
    st.subheader("Query indexed frames")
    q1, q2, q3, q4, q5 = st.columns([2, 2, 1, 1, 2])
    obj = q1.text_input("Object", placeholder="truck, person, blue ford, dog")
    zones = ["(any)"] + sorted(stats["zones"])
    zone = q2.selectbox("Zone", zones)
    start = q3.text_input("From", placeholder="22:00")
    end = q4.text_input("To", placeholder="05:00")
    text = q5.text_input("Free text", placeholder="hoodie")
    st.caption("Examples: object `truck` → all truck events · `person` from `22:00` to `05:00` → night activity "
               "(windows can wrap midnight) · free text `fence`.")
    try:
        res = tools.search_frames(object=obj or None, zone=None if zone == "(any)" else zone,
                                  start_time=start or None, end_time=end or None, text=text or None, limit=500)
        st.write(f"**{res['count']}** frame(s)")
        st.dataframe(pd.DataFrame(res["frames"]), hide_index=True, use_container_width=True)
    except ValueError as exc:
        st.error(f"Bad time value: {exc}. Use HH:MM.")

    with st.expander("Detections table (structured index)"):
        rows = [dict(r) for r in index.conn.execute(
            "SELECT frame_id, substr(ts,12,5) AS time, zone, object_type, subtype, color, make, model, action, "
            "clothing, label, entity_key, confidence FROM detections ORDER BY ts")]
        st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
    with st.expander("Tracked entities"):
        st.dataframe(pd.DataFrame(index.entity_stats()), hide_index=True, use_container_width=True)

# ----------------------------------------------------------------- alerts
with tab_alerts:
    sev = st.select_slider("Minimum severity", options=[s.value for s in Severity if s != Severity.INFO], value="LOW")
    al = index.query_alerts(min_severity=sev)
    st.dataframe(pd.DataFrame([{"time": a["ts"][11:16], "severity": f"{SEV_ICON.get(a['severity'], '')} {a['severity']}",
                                "message": a["message"], "rules": a["rule_ids"],
                                "recommendation": a["recommendation"]} for a in al]),
                 hide_index=True, use_container_width=True)
    st.subheader("Video summary")
    st.code(detailed_summary(index), language=None)
    st.subheader("Recommended actions")
    for r in recommendations(index):
        st.write("• " + r)

# ----------------------------------------------------------------- agent
with tab_agent:
    agent: SecurityAnalystAgent = st.session_state.agent
    st.caption(f"Mode: **{agent.mode}**. Follow-up questions keep context (e.g. ask about the F150, then "
               "'When was it last seen?').")
    examples = ["What objects were in the video?", "Show all truck events",
                "How many times did the blue Ford F150 enter today?", "When was it last seen?",
                "Any alerts at night?", "What should I do?", "Summarize the video"]
    cols = st.columns(len(examples))
    clicked = next((q for c, q in zip(cols, examples) if c.button(q, use_container_width=True)), None)
    for role, msg, trace in st.session_state.chat:
        with st.chat_message(role):
            st.markdown(msg.replace("\n", "  \n"))
            if trace:
                st.caption("tools: " + ", ".join(f"{t['tool']}({t['args']})" for t in trace))
    question = st.chat_input("Ask about the patrol…") or clicked
    if question:
        try:
            answer = agent.ask(question)
        except Exception as exc:
            answer = f"Agent error: {exc}"
        st.session_state.chat += [("user", question, None), ("assistant", answer, list(agent.trace))]
        st.rerun()

# ----------------------------------------------------------------- scale
with tab_scale:
    st.subheader("Scalability test")
    n = st.select_slider("Frames to generate", options=[1000, 5000, 10000, 25000, 50000], value=10000)
    if st.button("Run benchmark"):
        bpipe = SecurityPipeline(FrameIndex(":memory:"))
        t0 = time.perf_counter()
        with st.spinner(f"Processing {n:,} frames…"):
            bpipe.run(random_scenario(n, seed=1), collect=False)
        elapsed = time.perf_counter() - t0
        bst = bpipe.index.stats()
        b1, b2, b3 = st.columns(3)
        b1.metric("Throughput", f"{bst['frames'] / elapsed:,.0f} frames/s")
        b2.metric("Detections / alerts", f"{bst['detections']:,} / {bst['alerts']:,}")
        b3.metric("Entities in memory", len(bpipe.context.entities))
        qs = {"object=truck": lambda: bpipe.index.query_frames(object_query="truck", limit=100),
              "time 13:00-13:30": lambda: bpipe.index.query_frames(start="13:00", end="13:30", limit=1000),
              "full-text 'hoodie'": lambda: bpipe.index.query_frames(text="hoodie", limit=100),
              "alerts >= HIGH": lambda: bpipe.index.query_alerts(min_severity="HIGH")}
        lat = []
        for name, fn in qs.items():
            t = time.perf_counter(); fn(); lat.append({"query": name, "ms": round((time.perf_counter() - t) * 1000, 1)})
        st.dataframe(pd.DataFrame(lat), hide_index=True)
        st.caption(f"LLM context snapshot: {len(bpipe.context.snapshot())} characters, independent of frame count.")

# ----------------------------------------------------------------- about
with tab_about:
    st.markdown("""
**Pipeline:** telemetry + frame → fuse (zone from telemetry) → describe (simulated text / BLIP / GPT-4o-mini)
→ detect objects, actions, cues → track entities across the day → rules (merge, escalate, cooldown) → alert
→ SQLite index (frames, detections, alerts, FTS5).

**Agent:** LangChain tool-calling loop over `search_frames`, `get_alerts`, `entity_history`, `list_objects`,
`video_summary`, `recommend_actions`, with bounded context (snapshot + last 6 turns). Without an API key, an offline
analyst uses the same tools.
""")
    st.subheader("Scenario timeline")
    st.dataframe(pd.DataFrame([{"time": t, "zone": z, "frame description": d or "(telemetry only)"}
                               for t, z, d in DEFAULT_TIMELINE]), hide_index=True, use_container_width=True)
