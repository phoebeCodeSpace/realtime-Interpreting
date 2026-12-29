from __future__ import annotations

import logging
from typing import Any

from .config import settings
from .glossary import asr_prompt

logger = logging.getLogger(__name__)


class AsrEngine:
    """Lazy wrapper around WhisperLiveKit TranscriptionEngine (process singleton)."""

    def __init__(self) -> None:
        self._engine: Any | None = None
        self._init_error: str | None = None
        self._source_language = settings.source_language
        self._target_language = settings.target_language
        self._model = settings.whisper_model

    @property
    def ready(self) -> bool:
        return self._engine is not None

    @property
    def init_error(self) -> str | None:
        return self._init_error

    @property
    def source_language(self) -> str:
        return self._source_language

    @property
    def target_language(self) -> str:
        return self._target_language

    def ensure_started(
        self,
        *,
        source_language: str | None = None,
        target_language: str | None = None,
        model: str | None = None,
    ) -> Any:
        if self._engine is not None:
            return self._engine

        src = source_language or settings.source_language
        tgt = target_language or settings.target_language
        model_name = model or settings.whisper_model
        self._source_language = src
        self._target_language = tgt
        self._model = model_name

        try:
            from whisperlivekit import TranscriptionEngine
        except ImportError as exc:
            self._init_error = f"whisperlivekit not installed: {exc}"
            raise RuntimeError(self._init_error) from exc

        # WhisperLiveKit 0.2.x uses model_size (CLI --model). Unknown keys are ignored.
        # static_init_prompt keeps terminology relevant across the whole session.
        prompt = asr_prompt()
        common: dict[str, Any] = {
            "model_size": model_name,
            "lan": src,
            "pcm_input": True,
            "vad": True,
            "vac": True,
            "audio_min_len": settings.audio_min_len,
        }
        if prompt:
            common["static_init_prompt"] = prompt
        attempts: list[dict[str, Any]] = [
            {
                **common,
                "target_language": tgt,
                "backend": settings.backend,
            },
            {
                **common,
                "target_language": tgt,
            },
            dict(common),
        ]

        last_error: Exception | None = None
        for kwargs in attempts:
            try:
                self._engine = TranscriptionEngine(**kwargs)
                logger.info("TranscriptionEngine ready with kwargs=%s", kwargs)
                self._init_error = None
                return self._engine
            except TypeError as exc:
                last_error = exc
                logger.debug("TranscriptionEngine kwargs rejected %s: %s", kwargs, exc)
            except Exception as exc:  # noqa: BLE001
                last_error = exc
                logger.warning("TranscriptionEngine init failed for %s: %s", kwargs, exc)

        self._init_error = f"Failed to init TranscriptionEngine: {last_error}"
        raise RuntimeError(self._init_error) from last_error

    def create_processor(self) -> Any:
        engine = self.ensure_started()
        from whisperlivekit import AudioProcessor

        return AudioProcessor(transcription_engine=engine)


def normalize_front_data(payload: Any) -> dict[str, Any]:
    """Normalize WhisperLiveKit FrontData / dict into a plain dict."""
    if payload is None:
        return {}
    if hasattr(payload, "to_dict"):
        data = payload.to_dict()
    elif isinstance(payload, dict):
        data = payload
    else:
        data = dict(getattr(payload, "__dict__", {}) or {})
    return data if isinstance(data, dict) else {}
