"""Security analyst agent: answers questions about the monitored video/day.

Two interchangeable back-ends share the same tools (drone_agent.tools):

* LLM mode (LangChain tool-calling loop) when a chat model is configured.
* Offline mode: a deterministic intent router, so the prototype, the demo
  and the tests run with no API key.

Context management
------------------
The full history lives in the SQLite index, never in the prompt. Each turn the
LLM receives (1) a system prompt, (2) a bounded snapshot of the running
security context (counts, top entities, latest alerts), (3) the last N
conversation turns, and (4) results of the tools it decides to call. Prompt
size therefore stays flat whether the drone recorded 30 frames or 300,000.
"""
from __future__ import annotations

import json
import re
from collections import deque
from typing import Callable, Optional

from .indexing import FrameIndex
from .perception.detector import detect
from .tools import NIGHT, AnalystTools

SYSTEM_PROMPT = """You are the Security Analyst Agent for a docked drone that patrols the property "{property}".
You answer the owner's questions about what the drone saw, using ONLY data returned by your tools.
- Always call a tool before stating facts; never invent sightings, times or counts.
- Quote times as HH:MM and name the zone.
- When there is risk, finish with a short recommended action.
- Be concise (at most 6 sentences or a short list).

Current security context (bounded snapshot, query tools for details):
{snapshot}
"""


class SecurityAnalystAgent:
    def __init__(self, index: FrameIndex, llm=None, snapshot: Optional[Callable[[], str]] = None,
                 property_name: str = "the property", max_history_turns: int = 6, max_tool_rounds: int = 5):
        self.index = index
        self.tools = AnalystTools(index)
        self.llm = llm
        self.snapshot = snapshot or (lambda: "(see tools)")
        self.property_name = property_name
        self.history: deque[tuple[str, str]] = deque(maxlen=max_history_turns)
        self.max_tool_rounds = max_tool_rounds
        self.last_subject: Optional[str] = None
        self.trace: list[dict] = []   # tool calls of the last answer, for transparency/demo
        if llm is not None:
            self._lc_tools = {t.name: t for t in self.tools.as_langchain_tools()}
            self._llm_with_tools = llm.bind_tools(list(self._lc_tools.values()))

    @property
    def mode(self) -> str:
        return "llm" if self.llm is not None else "offline"

    def ask(self, question: str) -> str:
        self.trace = []
        answer = self._ask_llm(question) if self.llm is not None else self._ask_offline(question)
        self.history.append((question, answer))
        return answer

    # ================================================================ LLM mode
    def _ask_llm(self, question: str) -> str:
        from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage

        messages = [SystemMessage(SYSTEM_PROMPT.format(property=self.property_name, snapshot=self.snapshot()))]
        for q, a in self.history:
            messages += [HumanMessage(q), AIMessage(a)]
        messages.append(HumanMessage(question))
        for _ in range(self.max_tool_rounds):
            ai = self._llm_with_tools.invoke(messages)
            messages.append(ai)
            if not ai.tool_calls:
                return str(ai.content).strip()
            for call in ai.tool_calls:
                tool = self._lc_tools.get(call["name"])
                try:
                    result = tool.invoke(call["args"]) if tool else {"error": f"unknown tool {call['name']}"}
                except Exception as exc:  # surface tool errors to the model instead of crashing
                    result = {"error": str(exc)}
                self.trace.append({"tool": call["name"], "args": call["args"]})
                messages.append(ToolMessage(json.dumps(result, default=str)[:6000], tool_call_id=call["id"]))
        return str(self._llm_with_tools.invoke(messages).content).strip()

    # ============================================================ offline mode
    def _ask_offline(self, question: str) -> str:
        q = question.lower().strip()
        start, end = _time_window(q)
        zone = self._zone(q)
        subject = self._subject(question)

        def call(name: str, **kwargs):
            self.trace.append({"tool": name, "args": kwargs})
            return getattr(self.tools, name)(**kwargs)

        if re.search(r"summar|overview|recap|brief me", q) or \
                (re.search(r"what happened", q) and not (zone or start or subject)):
            return call("video_summary", detailed=bool(re.search(r"detail|full|everything", q)))["summary"]
        if re.search(r"recommend|what should|next step|action", q):
            recs = call("recommend_actions")["recommendations"]
            return "Recommended actions:\n" + "\n".join(f"- {r}" for r in recs) if recs else "No actions needed."
        if re.search(r"alert|threat|incident|danger|suspicious|security event", q):
            sev = "HIGH" if re.search(r"critical|serious|high", q) else "LOW"
            res = call("get_alerts", min_severity=sev, start_time=start, end_time=end)
            if not res["count"]:
                return "No alerts in that period."
            return f"{res['count']} alert(s):\n" + "\n".join(
                f"- {a['time']} [{a['severity']}] {a['message']} -> {a['recommendation']}" for a in res["alerts"])
        if re.search(r"what (objects|things|vehicles|people)|which (objects|vehicles|people)|"
                     r"what (did you|was) (see|seen)|inventory|who (was|came)", q) and not subject:
            return self._format_inventory(call("list_objects"), q)
        if subject and re.search(r"how many times|how often|how many|when|first|last|history|visits?|track", q):
            res = call("entity_history", object=subject)
            if not res["matches"]:
                return f"I have no record of {subject}."
            return "\n".join(self._format_history(e, q) for e in res["entities"])
        if subject or zone or start or re.search(r"show|find|list|search|events?|frames?", q):
            res = call("search_frames", object=subject, zone=zone, start_time=start, end_time=end,
                       text=None if subject or zone or start else _free_text(q))
            if not res["count"]:
                return "No matching frames found."
            head = f"{res['count']} matching frame(s)"
            return head + ":\n" + "\n".join(
                f"- {f['time']} frame {f['frame_id']} @ {f['zone']}: {f['description']}" for f in res["frames"])
        return ("I can summarise the day, list alerts, search frames (by object, zone or time) and track "
                "entities. Try: 'show all truck events', 'alerts at night', 'how many times did the blue Ford "
                "F150 enter?', 'what objects were in the video?'.")

    # ---------------------------------------------------------------- helpers
    def _subject(self, question: str) -> Optional[str]:
        dets = [d for d in detect(question) if d.object_type != "hazard" or "fire" in question.lower()]
        q = question.lower()
        if dets:
            d = dets[0]
            parts = [d.color, d.make, d.model] if d.object_type == "vehicle" else []
            words = [p for p in parts if p]
            if d.object_type == "vehicle" and re.search(r"\b(truck|suv|van|car|sedan|vehicle)s?\b", q):
                words.append(re.search(r"\b(truck|suv|van|car|sedan|vehicle)s?\b", q).group(1))
            if d.object_type == "person":
                words = [f"person in {d.clothing}"] if d.clothing else ["person"]
            subject = " ".join(words) or d.subtype or d.object_type
            self.last_subject = subject
            return subject
        if self.last_subject and re.search(r"\b(it|its|that|this|same|they|them|he|she|the vehicle|the person)\b", q):
            return self.last_subject
        return None

    def _zone(self, q: str) -> Optional[str]:
        for z in self.index.stats()["zones"]:
            if z.lower() in q:
                return z
        return None

    @staticmethod
    def _format_inventory(res: dict, q: str) -> str:
        ents = res["entities"]
        if "vehicle" in q:
            ents = [e for e in ents if e["type"] == "vehicle"]
        elif re.search(r"people|who", q):
            ents = [e for e in ents if e["type"] == "person"]
        by_type = ", ".join(f"{r['detections']} {r['subtype'] or r['object_type']}" for r in res["by_type"])
        lines = [f"Detections by type: {by_type}.", "Distinct entities:"]
        lines += [f"- {e['entity']} ({e['type']}): {e['sightings']} sighting(s), {e['first_seen']}-{e['last_seen']}"
                  for e in ents]
        return "\n".join(lines)

    @staticmethod
    def _format_history(e: dict, q: str) -> str:
        if re.search(r"enter|visit|come|came|arriv", q):
            head = f"{e['entity']} entered {e['entries']} time(s)"
            times = [t["time"] for t in e["timeline"] if t["action"] == "entering"]
            return head + (f" ({', '.join(times)})." if times else ".")
        if re.search(r"leave|left|exit", q):
            times = [t["time"] for t in e["timeline"] if t["action"] == "exiting"]
            return f"{e['entity']} left {e['exits']} time(s)" + (f" ({', '.join(times)})." if times else ".")
        if "last" in q:
            t = e["timeline"][-1]
            return f"{e['entity']} was last seen at {t['time']} at {t['zone']} ({t['action'] or 'present'})."
        if "first" in q:
            t = e["timeline"][0]
            return f"{e['entity']} was first seen at {t['time']} at {t['zone']} ({t['action'] or 'present'})."
        tl = "; ".join(f"{t['time']} {t['zone']}{' ' + t['action'] if t['action'] else ''}" for t in e["timeline"])
        return f"{e['entity']}: {e['sightings']} sighting(s), {e['entries']} entr(ies). Timeline: {tl}."


def _time_window(q: str) -> tuple[Optional[str], Optional[str]]:
    hhmm = r"(\d{1,2}:\d{2})"
    if (m := re.search(rf"(?:between|from)\s+{hhmm}\s+(?:and|to|-)\s+{hhmm}", q)):
        return m.group(1).zfill(5), m.group(2).zfill(5)
    if (m := re.search(rf"\bafter\s+{hhmm}", q)):
        return m.group(1).zfill(5), None
    if (m := re.search(rf"\bbefore\s+{hhmm}", q)):
        return None, m.group(1).zfill(5)
    if (m := re.search(rf"\bat\s+{hhmm}", q)):
        return m.group(1).zfill(5), m.group(1).zfill(5)
    if re.search(r"\b(night|midnight|overnight)\b", q):
        return NIGHT
    if "morning" in q:
        return "05:00", "12:00"
    if "afternoon" in q:
        return "12:00", "17:00"
    if "evening" in q:
        return "17:00", "22:00"
    return None, None


_STOP = {"show", "me", "all", "the", "find", "list", "any", "events", "event", "frames", "frame", "with", "of",
         "a", "an", "search", "for", "were", "was", "there", "what", "in", "video", "please", "did", "you", "see"}


def _free_text(q: str) -> Optional[str]:
    words = [w for w in re.findall(r"[a-z0-9]+", q) if w not in _STOP and len(w) > 2]
    return " ".join(words) or None
