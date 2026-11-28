"""Smoke test of the Streamlit dashboard using Streamlit's headless AppTest."""
from pathlib import Path

import pytest

pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest  # noqa: E402

APP = str(Path(__file__).resolve().parents[1] / "app.py")


def test_dashboard_loads_and_agent_answers(monkeypatch):
    monkeypatch.setenv("DRONE_AGENT_LLM", "none")
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception
    assert [m.value for m in at.metric][:3] == ["32", "31", "10"]
    at.chat_input[0].set_value("How many times did the blue Ford F150 enter today?").run()
    assert not at.exception
    assert any("entered 2 time(s)" in m.markdown[0].value for m in at.chat_message if m.markdown)


def test_dashboard_processes_sample_text_feed(monkeypatch):
    monkeypatch.setenv("DRONE_AGENT_LLM", "none")
    at = AppTest.from_file(APP, default_timeout=60).run()
    at.sidebar.radio[0].set_value("Sample text feed").run()
    at.sidebar.button[0].click().run()
    assert not at.exception
    assert at.metric[0].value == "8"
