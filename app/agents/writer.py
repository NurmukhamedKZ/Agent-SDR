"""
Writer Agent — generates personalized outreach messages via Claude Sonnet.

v1 stub: marks stage as done and passes state through.
Full implementation planned for Week 5-6.
"""
from app.graph.pipeline import SDRState


async def writer_node(state: SDRState, instructions: str = "") -> SDRState:
    state["stage"] = "done"
    return state
