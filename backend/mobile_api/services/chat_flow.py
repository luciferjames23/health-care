"""What one chat turn works with, and the step a conversation is at (table mobile_chat_flows).

The agent keeps its own state in messages.metadata and does not know these flows.
"""
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, NamedTuple, Optional

from mobile_api.services import db, repo

KEEP_FOR = timedelta(minutes=30)


class Answer(NamedTuple):
    text: str
    intent: str
    quick_replies: List[Dict[str, str]] = []
    action: Optional[Dict[str, Any]] = None
    attachments: List[Dict[str, str]] = []
    reset: bool = False  # forget the agent's state
    cards: List[Dict[str, Any]] = []


class Turn(NamedTuple):
    """The patient belongs to the account. Ids the app sends with a tap are not checked yet."""
    phone: str
    patient: Dict[str, Any]
    conversation_id: int
    language: str


class Flow(NamedTuple):
    id: int
    flow: str
    step: str
    data: Dict[str, Any]
    version: int

    def card(self, card_type: str, **fields: Any) -> Dict[str, Any]:
        return {"type": card_type, "flow_id": self.id, "version": self.version, **fields}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def load(turn: Turn) -> Optional[Flow]:
    with db.transaction() as cur:
        row = repo.flow_get(cur, turn.conversation_id, _now())
    return Flow(**row) if row else None


def save(turn: Turn, flow: str, step: str, data: Dict[str, Any]) -> Flow:
    with db.transaction() as cur:
        now = _now()
        return Flow(**repo.flow_save(cur, turn.conversation_id, flow, step, data, now, now + KEEP_FOR))


def current(turn: Turn, action: Any) -> Optional[Flow]:
    """The flow, if the tapped card shows its latest step."""
    flow = load(turn)
    return flow if flow and (flow.id, flow.version) == (action.flow_id, action.version) else None
