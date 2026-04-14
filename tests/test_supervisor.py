import pytest
from pydantic import ValidationError

from app.agents.supervisor import SupervisorDecision


def test_supervisor_decision_valid():
    d = SupervisorDecision(
        next_action="scout",
        reason="No leads found yet",
        instructions="Focus on SaaS companies in Almaty",
        retry_count=0,
    )
    assert d.next_action == "scout"
    assert d.retry_count == 0


def test_supervisor_decision_defaults():
    d = SupervisorDecision(
        next_action="done",
        reason="Pipeline complete",
        instructions="",
    )
    assert d.retry_count == 0


def test_supervisor_decision_invalid_action():
    with pytest.raises(ValidationError):
        SupervisorDecision(
            next_action="invalid_action",
            reason="test",
            instructions="",
        )


def test_supervisor_decision_all_actions():
    for action in ("scout", "write", "qualify", "escalate", "done"):
        d = SupervisorDecision(next_action=action, reason="r", instructions="i")
        assert d.next_action == action
