from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from pydantic import BaseModel, Field

from .asr import AsrEngine
from .config import settings
from .glossary import add_term, delete_term, list_terms
from .session import SessionManager

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger("interpreting")


class StartRequest(BaseModel):
    source_language: str | None = None
    target_language: str | None = None
    summary_interval_sec: int | None = Field(default=None, ge=15, le=600)
    ollama_model: str | None = None
    device_name: str | None = None
    audio_source: str | None = None  # microphone | system


class GlossaryTermRequest(BaseModel):
    source: str = Field(min_length=1, max_length=120)
    target: str = Field(min_length=1, max_length=120)


@asynccontextmanager
async def lifespan(app: FastAPI):
    import asyncio

    asr = AsrEngine()
    app.state.asr = asr
    app.state.session = SessionManager(asr)

    async def _warm() -> None:
        try:
            await asyncio.to_thread(asr.ensure_started)
            logger.info("ASR engine warmed")
        except Exception as exc:  # noqa: BLE001
            logger.warning("ASR warm start deferred: %s", exc)

    warm_task = asyncio.create_task(_warm())
    yield
    warm_task.cancel()
    session: SessionManager = app.state.session
    try:
        await session.stop()
    except Exception:  # noqa: BLE001
        pass


app = FastAPI(title="Interpreting Server", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins + ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health() -> dict[str, Any]:
    session: SessionManager = app.state.session
    return await session.refresh_health()


@app.post("/session/start")
async def session_start(body: StartRequest | None = None) -> dict[str, Any]:
    session: SessionManager = app.state.session
    payload = body or StartRequest()
    try:
        return await session.start(
            source_language=payload.source_language,
            target_language=payload.target_language,
            summary_interval_sec=payload.summary_interval_sec,
            ollama_model=payload.ollama_model,
            device_name=payload.device_name,
            audio_source=payload.audio_source,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@app.post("/session/stop")
async def session_stop() -> dict[str, Any]:
    session: SessionManager = app.state.session
    return await session.stop()


@app.get("/session/recording")
async def session_recording() -> Response:
    """Download the latest session audio as WAV (available during/after capture)."""
    session: SessionManager = app.state.session
    exported = session.export_recording_wav()
    if exported is None:
        raise HTTPException(status_code=404, detail="暂无录音可导出")
    data, filename = exported
    return Response(
        content=data,
        media_type="audio/wav",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/glossary")
async def glossary_list() -> dict[str, Any]:
    return {"terms": list_terms()}


@app.post("/glossary")
async def glossary_add(body: GlossaryTermRequest) -> dict[str, Any]:
    try:
        term = add_term(body.source, body.target)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "term": term, "terms": list_terms()}


@app.delete("/glossary/{term_id}")
async def glossary_delete(term_id: str) -> dict[str, Any]:
    ok = delete_term(term_id)
    if not ok:
        raise HTTPException(status_code=404, detail="术语不存在")
    return {"ok": True, "terms": list_terms()}


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket) -> None:
    session: SessionManager = app.state.session
    await session.register(websocket)
    try:
        while True:
            # Client may send ping/control JSON; ignore content for MVP
            await websocket.receive_text()
    except WebSocketDisconnect:
        session.unregister(websocket)
    except Exception:  # noqa: BLE001
        session.unregister(websocket)


def run() -> None:
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        reload=False,
        log_level="info",
    )


if __name__ == "__main__":
    run()
