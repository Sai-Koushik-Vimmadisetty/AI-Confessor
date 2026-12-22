"""Language models behind one small interface: messages in, text out as it is written."""

import asyncio
import logging
import re
from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any, ClassVar, Protocol

import anthropic
import openai

from .config import ProviderName, Settings
from .safety import Concern, screen

log = logging.getLogger(__name__)

Messages = list[dict[str, str]]


class LLMError(Exception):
    """A failure with a message that is safe to show. Provider detail goes to the log only."""

    def __init__(self, code: str, public: str, *, retryable: bool = True, detail: str = ""):
        super().__init__(detail or code)
        self.code = code
        self.public = public
        self.retryable = retryable


def _busy(detail: str) -> LLMError:
    return LLMError("llm_busy", "I can't answer just now. Try again in a moment.", detail=detail)


def _setup(detail: str) -> LLMError:
    return LLMError(
        "llm_setup",
        "The server isn't set up to reply. Its owner needs to check the model settings.",
        retryable=False,
        detail=detail,
    )


def _describe(exc: Exception) -> str:
    """Error type, status and request id. Never the message: it can hold keys or content."""
    parts = [type(exc).__name__]
    for name in ("status_code", "request_id"):
        if value := getattr(exc, name, None):
            parts.append(f"{name}={value}")
    return " ".join(parts)


def _translate(exc: Exception) -> LLMError:
    detail = _describe(exc)
    status = getattr(exc, "status_code", None)
    if status in (400, 401, 403, 404):
        return _setup(detail)
    return _busy(detail)


class LLM(Protocol):
    name: str
    model: str

    def stream(self, system: str, messages: Messages) -> AsyncGenerator[str]: ...


class AnthropicLLM:
    name = "anthropic"

    def __init__(self, settings: Settings, client: anthropic.AsyncAnthropic | None = None):
        key = settings.anthropic_api_key
        self._client = client or anthropic.AsyncAnthropic(
            api_key=key.get_secret_value() if key else None, max_retries=2, timeout=60.0
        )
        self.model = settings.anthropic_model
        self._max_tokens = settings.llm_max_tokens
        self._effort = settings.anthropic_effort

    async def stream(self, system: str, messages: Messages) -> AsyncGenerator[str]:
        options: dict[str, Any] = {}
        if self._effort != "none":
            options["output_config"] = {"effort": self._effort}
        try:
            async with self._client.messages.stream(
                model=self.model,
                max_tokens=self._max_tokens,
                system=system,
                messages=messages,  # type: ignore[arg-type]
                **options,
            ) as stream:
                async for text in stream.text_stream:
                    yield text
                final = await stream.get_final_message()
        except anthropic.APIError as exc:
            raise _translate(exc) from exc
        if final.stop_reason == "refusal":
            raise LLMError(
                "llm_declined",
                "I can't respond to that one. You can put it another way.",
                retryable=False,
                detail="stop_reason=refusal",
            )


class OpenAILLM:
    name = "openai"

    def __init__(self, settings: Settings, client: openai.AsyncOpenAI | None = None):
        key = settings.openai_api_key
        self._client = client or openai.AsyncOpenAI(
            api_key=key.get_secret_value() if key else "not-needed",
            base_url=settings.openai_base_url or None,
            max_retries=2,
            timeout=60.0,
        )
        self.model = settings.openai_model
        # OpenAI wants the newer name. Compatible servers mostly know the older one.
        limit = "max_tokens" if settings.openai_base_url else "max_completion_tokens"
        self._options: dict[str, Any] = {limit: settings.llm_max_tokens}

    async def stream(self, system: str, messages: Messages) -> AsyncGenerator[str]:
        try:
            stream: Any = await self._client.chat.completions.create(
                model=self.model,
                messages=[{"role": "system", "content": system}, *messages],  # type: ignore[list-item]
                stream=True,
                **self._options,
            )
            async with stream:
                async for chunk in stream:
                    # Usage and content-filter chunks arrive with no choices.
                    if chunk.choices and (text := chunk.choices[0].delta.content):
                        yield text
        except openai.APIError as exc:
            raise _translate(exc) from exc


class MockLLM:
    """A scripted stand-in, so the whole app runs with no key. It does not understand you."""

    name = "mock"
    model = "mock"

    _REPLIES = (
        "You said, “{echo}.” What's the part of that you keep coming back to?",
        "Okay. That sounds like it's been sitting with you for a while, and I'm glad you said it "
        "out loud. If a friend told you the same thing, what would you say to them?",
        "Thank you for telling me. There's what happened, and then there's what you've been "
        "telling yourself about it. Which one is heavier?",
        "That makes sense to me. You don't have to fix it tonight. What would make tomorrow "
        "a little easier?",
    )
    _CARE: ClassVar = {
        Concern.SELF: "I'm really glad you told me, and I want to ask you directly. Are you "
        "thinking about ending your life? You don't have to hold this alone. There are people on "
        "your screen you can reach right now, and I'd like you to contact one of them.",
        Concern.DANGER: "I believe you, and I'm glad you told me. Are you safe right now? If "
        "you're not, please call emergency services. The people on your screen can help too.",
        Concern.OTHERS: "I'm glad you said that instead of doing it. I want everyone to be safe, "
        "you included. Can you get some distance from them right now, and call someone?",
    }

    def __init__(self, first_token_ms: int = 150, tokens_per_second: float = 40.0):
        self._first = first_token_ms / 1000
        self._gap = 1 / tokens_per_second

    async def stream(self, system: str, messages: Messages) -> AsyncGenerator[str]:
        said = messages[-1]["content"] if messages else ""
        turn = sum(m["role"] == "user" for m in messages) - 1
        found = screen(said)
        if found:
            reply = self._CARE[sorted(found.concerns, key=list(Concern).index)[0]]
        else:
            clause = re.split(r"[.,;!?\n]", said)[0]
            echo = " ".join(clause.split()[:10])
            reply = self._REPLIES[turn % len(self._REPLIES)].format(echo=echo)
        await asyncio.sleep(self._first)
        for i, word in enumerate(reply.split(" ")):
            if i:
                await asyncio.sleep(self._gap)
            yield word if i == 0 else f" {word}"


class ReliableLLM:
    """Adds a first-word timeout and, optionally, a second provider to fall back on."""

    def __init__(self, primary: LLM, fallback: LLM | None, first_token_timeout_s: float):
        self._models = [primary] + ([fallback] if fallback else [])
        self._timeout = first_token_timeout_s
        self.name = primary.name
        self.model = primary.model

    async def stream(self, system: str, messages: Messages) -> AsyncGenerator[str]:
        for i, model in enumerate(self._models):
            started = False
            tokens = model.stream(system, messages)
            try:
                async for token in self._with_deadline(tokens):
                    started = True
                    yield token
                return
            except LLMError as exc:
                log.warning("llm failed provider=%s %s", model.name, exc)
                last = i == len(self._models) - 1
                # Once words are out, switching models would change the voice mid-sentence.
                if started or last or exc.code == "llm_declined":
                    raise
            finally:
                await tokens.aclose()

    async def _with_deadline(self, tokens: AsyncIterator[str]) -> AsyncIterator[str]:
        try:
            async with asyncio.timeout(self._timeout):
                first = await anext(tokens, None)
        except TimeoutError as exc:
            raise _busy("no first token in time") from exc
        if first is None:
            raise _busy("empty reply")
        yield first
        async for token in tokens:
            yield token


def _build(name: ProviderName, settings: Settings) -> LLM:
    if not settings.provider_ready(name):
        raise ValueError(f"LLM provider {name!r} is selected but its API key is not set")
    if name == "anthropic":
        return AnthropicLLM(settings)
    if name == "openai":
        return OpenAILLM(settings)
    return MockLLM(settings.mock_first_token_ms, settings.mock_tokens_per_second)


def build_llm(settings: Settings) -> ReliableLLM:
    primary = _build(settings.provider, settings)
    fallback = _build(settings.llm_fallback, settings) if settings.llm_fallback else None
    return ReliableLLM(primary, fallback, settings.llm_first_token_timeout_s)
