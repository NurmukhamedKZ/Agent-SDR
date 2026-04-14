"""
Supervisor Agent — LLM-backed orchestrator that owns the SDR pipeline execution loop.

Uses gpt-5.4-nano with structured output to decide the next action each iteration.
Not an agent loop — one inference call per iteration.
"""
import logging
from typing import Literal

from pydantic import BaseModel

logger = logging.getLogger(__name__)


class SupervisorDecision(BaseModel):
    """Supervisor's routing decision returned after each pipeline iteration."""

    next_action: Literal["scout", "write", "qualify", "escalate", "done"]
    reason: str          # logged every iteration for auditability
    instructions: str    # injected into the chosen node's user prompt
    retry_count: int = 0 # supervisor self-tracks retries across iterations
