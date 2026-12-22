"""What was said, and how long the server remembers it.

Conversations live in this process's memory and nowhere else. That is a
privacy choice as much as a simple one: there is no file, database or log to
leak. The cost is that a restart forgets everyone, and running several server
processes needs sticky routing.
"""

import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from .safety import Concern

Role = Literal["user", "assistant"]


@dataclass
class Message:
    role: Role
    text: str
    turn: int


class Conversation:
    def __init__(self, max_messages: int, max_chars: int):
        self._messages: list[Message] = []
        self._max_messages = max_messages
        self._max_chars = max_chars
        self.concerns: frozenset[Concern] = frozenset()

    def add_user(self, text: str, turn: int) -> None:
        self._messages.append(Message("user", text, turn))
        self._trim()

    def set_reply(self, text: str, turn: int) -> None:
        """Record, replace or (when empty) remove the reply to a turn.

        Replies are cut down to what the listener heard when they interrupt, so
        the model never refers back to words that were never spoken.
        """
        self._messages = [
            m for m in self._messages if not (m.role == "assistant" and m.turn == turn)
        ]
        if text.strip():
            at = next(
                (i for i, m in enumerate(self._messages) if m.turn > turn), len(self._messages)
            )
            self._messages.insert(at, Message("assistant", text.strip(), turn))

    @property
    def awaiting_reply(self) -> bool:
        return bool(self._messages) and self._messages[-1].role == "user"

    def for_model(self) -> list[dict[str, str]]:
        """Alternating turns that start with the user, as model APIs expect."""
        merged: list[dict[str, str]] = []
        for message in self._messages:
            if not merged and message.role == "assistant":
                continue
            if merged and merged[-1]["role"] == message.role:
                merged[-1]["content"] += "\n" + message.text
            else:
                merged.append({"role": message.role, "content": message.text})
        return merged

    def transcript(self) -> list[dict[str, str]]:
        return [{"role": m.role, "text": m.text} for m in self._messages]

    def clear(self) -> None:
        self._messages.clear()
        self.concerns = frozenset()

    def _trim(self) -> None:
        total = sum(len(m.text) for m in self._messages)
        while len(self._messages) > 1 and (
            len(self._messages) > self._max_messages or total > self._max_chars
        ):
            total -= len(self._messages.pop(0).text)
        while len(self._messages) > 1 and self._messages[0].role == "assistant":
            self._messages.pop(0)


@dataclass
class Session:
    token: str
    conversation: Conversation
    next_turn: int = 1
    # Closes the socket that holds this session, if one does.
    kick: Callable[[], None] | None = None
    left_at: float | None = None
    # Which connection holds the session. Stops a replaced one from releasing it.
    holder: object | None = field(default=None, repr=False)


class SessionStore:
    def __init__(
        self,
        new_conversation: Callable[[], Conversation],
        ttl_s: float,
        clock: Callable[[], float] = time.monotonic,
    ):
        self._new_conversation = new_conversation
        self._ttl = ttl_s
        self._clock = clock
        self._sessions: dict[str, Session] = {}

    def open(
        self, resume: str | None, holder: object, kick: Callable[[], None]
    ) -> tuple[Session, bool]:
        """Return (session, resumed)."""
        self.sweep()
        session = self._sessions.get(resume) if resume else None
        resumed = session is not None
        if session is None:
            session = Session(secrets.token_urlsafe(32), self._new_conversation())
            self._sessions[session.token] = session
        elif session.kick:
            session.kick()
        session.holder, session.kick, session.left_at = holder, kick, None
        return session, resumed

    def leave(self, session: Session, holder: object) -> None:
        if session.holder is not holder:
            return  # Another tab already took over.
        session.holder = session.kick = None
        session.left_at = self._clock()
        if not session.conversation.transcript():
            del self._sessions[session.token]  # Nothing to come back to.
        self.sweep()

    def erase(self, session: Session) -> None:
        session.conversation.clear()

    def sweep(self) -> None:
        now = self._clock()
        expired = [
            token
            for token, s in self._sessions.items()
            if s.left_at is not None and now - s.left_at >= self._ttl
        ]
        for token in expired:
            self._sessions.pop(token).conversation.clear()

    def __len__(self) -> int:
        return len(self._sessions)
