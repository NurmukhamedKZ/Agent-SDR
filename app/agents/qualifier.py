"""
Qualifier Agent — classifies incoming replies as interested/not_interested/question.

Stub: planned for Week 7+.
"""
from app.graph.pipeline import SDRState


async def qualifier_node(state: SDRState, instructions: str = "") -> SDRState:
    state["stage"] = "done"
    return state
