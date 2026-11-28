"""Agent Q&A: offline router and the LangChain tool-calling loop (with a scripted fake model)."""
import pytest
from langchain_core.messages import AIMessage

from drone_agent.agent import SecurityAnalystAgent
from drone_agent.summary import summarize_one_sentence


@pytest.fixture
def agent(day_run):
    pipe, _, _ = day_run
    return SecurityAnalystAgent(pipe.index, snapshot=pipe.context.snapshot)


def test_what_objects_were_in_the_video(agent):
    ans = agent.ask("What objects were in the video?")
    for label in ("Blue Ford F150", "Black SUV", "Person in dark hoodie", "Dog", "Fox"):
        assert label in ans


def test_show_all_truck_events(agent):
    ans = agent.ask("show all truck events")
    assert ans.startswith("6 matching frame(s)")


def test_count_entries_and_follow_up(agent):
    assert agent.ask("How many times did the blue Ford F150 enter today?") == \
        "Blue Ford F150 entered 2 time(s) (08:15, 11:50)."
    assert agent.ask("When was it last seen?") == \
        "Blue Ford F150 was last seen at 15:05 at Main Gate (exiting)."


def test_alerts_at_night(agent):
    ans = agent.ask("Were there any alerts at night?")
    assert "Person loitering at main gate, 00:01." in ans
    assert "Blue Ford F150 entered twice" not in ans


def test_serious_alerts_only(agent):
    ans = agent.ask("show critical alerts")
    assert "[LOW]" not in ans and "[MEDIUM]" not in ans


def test_recommendations(agent):
    assert "spotlight" in agent.ask("What should I do?")


def test_one_sentence_summary(day_run):
    pipe, _, _ = day_run
    s = summarize_one_sentence(pipe.index)
    assert s.count(".") >= 1 and "32 frames" in s and "Person loitering at main gate" in s


def test_bounded_history(agent):
    for i in range(20):
        agent.ask("summarize")
    assert len(agent.history) == 6


def test_snapshot_is_bounded(day_run):
    pipe, _, _ = day_run
    assert len(pipe.context.snapshot().splitlines()) <= 3 + 10 + 1 + 5


class ScriptedChatModel:
    """Minimal stand-in for a LangChain chat model: replays scripted AIMessages."""

    def __init__(self, script):
        self.script = list(script)
        self.seen = []

    def bind_tools(self, tools):
        self.tool_names = [t.name for t in tools]
        return self

    def invoke(self, messages):
        self.seen.append(list(messages))  # copy: the agent keeps appending to its list
        return self.script.pop(0)


def test_langchain_tool_loop(day_run):
    pipe, _, _ = day_run
    llm = ScriptedChatModel([
        AIMessage(content="", tool_calls=[{"name": "entity_history", "args": {"object": "blue ford f150"},
                                           "id": "call_1"}]),
        AIMessage(content="The Blue Ford F150 entered twice, at 08:15 and 11:50."),
    ])
    agent = SecurityAnalystAgent(pipe.index, llm=llm, snapshot=pipe.context.snapshot)
    assert agent.mode == "llm"
    assert "twice" in agent.ask("How often did the F150 come in?")
    assert agent.trace == [{"tool": "entity_history", "args": {"object": "blue ford f150"}}]
    tool_msg = llm.seen[1][-1]
    assert '"entries": 2' in tool_msg.content             # real tool output was fed back to the model
    assert "Frames processed: 32" in llm.seen[0][0].content  # context snapshot is in the system prompt
    assert set(llm.tool_names) >= {"search_frames", "get_alerts", "entity_history", "video_summary"}
