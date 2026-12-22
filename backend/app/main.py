"""The web app: one socket for conversations, and a few small endpoints beside it."""

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Response, WebSocket
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from . import __version__, metrics, protocol
from .config import Settings
from .connection import Connection, Services
from .conversation import Conversation, SessionStore
from .limits import Limits, origin_allowed
from .llm import LLM, build_llm
from .safety import support_card
from .speech.engines import EdgeVoice, Speech, load_speech

log = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    *,
    llm: LLM | None = None,
    speech: Callable[[Settings], Speech] = load_speech,
) -> FastAPI:
    settings = settings or Settings()
    logging.basicConfig(
        level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s %(message)s"
    )
    # These log request URLs and bodies at INFO and DEBUG.
    for noisy in ("httpx", "httpx2", "httpcore", "httpcore2", "anthropic", "openai"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.services = Services(
            settings=settings,
            llm=llm or build_llm(settings),
            speech=await asyncio.to_thread(speech, settings),
            sessions=SessionStore(
                lambda: Conversation(settings.max_history_messages, settings.max_history_chars),
                settings.session_ttl_s,
            ),
            limits=Limits(
                settings.max_sessions,
                settings.max_sessions_per_ip,
                settings.turns_per_minute_per_ip,
                settings.daily_turn_limit,
            ),
        )
        log.info("ready version=%s model=%s", __version__, app.state.services.llm.model)
        sweeper = asyncio.create_task(_sweep(app.state.services.sessions))
        yield
        sweeper.cancel()

    app = FastAPI(title="AI Confessor", version=__version__, lifespan=lifespan)

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.get("/api/config")
    async def client_config() -> dict[str, Any]:
        """What the page needs to know, including who gets to see what is said."""
        s: Services = app.state.services
        voice = s.speech.voice
        return {
            "protocol": protocol.PROTOCOL_VERSION,
            "demo": s.llm.name == "mock",
            "model": s.llm.model,
            "needs_access_code": settings.access_code is not None,
            "voice_input": s.speech.ears is not None,
            "max_text_chars": protocol.MAX_TEXT_CHARS,
            "privacy": {
                "replies": s.llm.name,
                "backup": settings.llm_fallback or None,
                "own_model_server": bool(settings.openai_base_url),
                "voice": "device"
                if voice is None
                else "microsoft"
                if isinstance(voice, EdgeVoice)
                else "server",
                "keep_minutes": round(settings.session_ttl_s / 60),
            },
            "support": support_card(settings.support_region),
        }

    @app.get("/metrics", include_in_schema=False)
    async def prometheus() -> Response:
        # The bundled web server does not forward this path to the internet.
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    @app.websocket("/ws/chat")
    async def chat(ws: WebSocket) -> None:
        s: Services = app.state.services
        ip = ws.client.host if ws.client else "unknown"
        await ws.accept()
        if not origin_allowed(ws.headers.get("origin"), ws.headers.get("host"), settings.origins):
            metrics.REJECTED.labels("origin").inc()
            await ws.close(protocol.CLOSE_BAD_ORIGIN, "origin not allowed")
            return
        if not s.limits.connect(ip):
            metrics.REJECTED.labels("busy").inc()
            await ws.close(protocol.CLOSE_BUSY, "too many connections")
            return
        metrics.SESSIONS.inc()
        try:
            await Connection(ws, s, ip).run()
        finally:
            metrics.SESSIONS.dec()
            s.limits.disconnect(ip)

    return app


async def _sweep(sessions: SessionStore) -> None:
    while True:
        await asyncio.sleep(30)
        sessions.sweep()
