from pydantic import BaseModel
from langchain.messages import AnyMessage
from typing_extensions import TypedDict, Annotated
import operator

from typing import TypedDict, Literal


class Lead(BaseModel):
    company_name: str
    telegram_handle: str
    description: str
    source: str  # "telegram_channel" | "2gis"

class Message(BaseModel):
    lead: Lead
    text: str
    approved: bool = False
    sent_at: str | None = None

class Response(BaseModel):
    message: Message
    reply_text: str
    intent: Literal['interested', 'not_interested', 'question'] | None = None
    received_at: str = ""


class SDRState(TypedDict):
    customer_id: str
    leads: list[Lead]
    messages: list[Message]
    responses: list[Response]
    errors: list[str]
    stage: Literal['scout', 'write', 'qualify', 'done']


