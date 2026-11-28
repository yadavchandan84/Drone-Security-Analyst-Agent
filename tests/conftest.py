import pytest

from drone_agent import FrameIndex, SecurityPipeline
from drone_agent.simulator import default_scenario


@pytest.fixture
def day_run():
    """The built-in 24h scenario processed into an in-memory index."""
    pipe = SecurityPipeline(FrameIndex(":memory:"))
    results = pipe.run(default_scenario())
    logs = [m for r in results for m in r.logs]
    alerts = [a for r in results for a in r.alerts]
    return pipe, logs, alerts
