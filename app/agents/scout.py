from langchain_openai import ChatOpenAI
from langchain.messages import HumanMessage, SystemMessage, AIMessage
from langchain.tools import tool

from app.graph.pipeline import SDRState



async def scout_node(state: SDRState) -> SDRState:
