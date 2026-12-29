from __future__ import annotations

import logging
import re
from typing import Any

import httpx

from .config import settings
from .glossary import apply_glossary, glossary_hint

logger = logging.getLogger(__name__)


async def check_ollama(base_url: str | None = None, model: str | None = None) -> dict[str, Any]:
    base = (base_url or settings.ollama_base_url).rstrip("/")
    model_name = model or settings.ollama_model
    try:
        async with httpx.AsyncClient(timeout=3.0) as client:
            resp = await client.get(f"{base}/api/tags")
            resp.raise_for_status()
            tags = resp.json()
            names = [m.get("name", "") for m in tags.get("models", [])]
            has_model = any(model_name == n or n.startswith(f"{model_name}:") or n.startswith(model_name) for n in names)
            return {"ok": True, "model": model_name, "has_model": has_model, "models": names}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "model": model_name, "has_model": False, "error": str(exc)}


def _parse_bullets(text: str) -> list[str]:
    bullets: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        line = re.sub(r"^[-*•]\s+", "", line)
        line = re.sub(r"^\d+[.)、]\s*", "", line)
        if line:
            bullets.append(line)
    if not bullets and text.strip():
        bullets = [text.strip()]
    return bullets[:8]


async def translate_text(
    text: str,
    *,
    source_language: str = "en",
    target_language: str = "zh",
    base_url: str | None = None,
    model: str | None = None,
) -> str:
    """Fast Ollama fallback when WhisperLiveKit/NLLB translation lags."""
    cleaned = (text or "").strip()
    if not cleaned:
        return ""

    base = (base_url or settings.ollama_base_url).rstrip("/")
    model_name = model or settings.ollama_model
    src = source_language or "en"
    tgt = target_language or "zh"
    lang_name = {
        "zh": "简体中文",
        "en": "English",
        "auto": "the target language",
    }.get(tgt, tgt)

    system = (
        f"You are a simultaneous interpreter. Translate the user's text into {lang_name}. "
        "Output only the translation. Keep proper nouns. No quotes, no preface."
    )
    if src and src != "auto":
        system += f" Source language hint: {src}."
    hint = glossary_hint()
    if hint:
        system += "\n" + hint

    payload = {
        "model": model_name,
        "stream": False,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": cleaned},
        ],
        "options": {"temperature": 0.1},
    }

    async with httpx.AsyncClient(timeout=45.0) as client:
        resp = await client.post(f"{base}/api/chat", json=payload)
        resp.raise_for_status()
        data = resp.json()
        content = (
            data.get("message", {}).get("content")
            or data.get("response")
            or ""
        ).strip()
        if not content:
            raise RuntimeError(f"Empty Ollama translation: {data}")
        return apply_glossary(content)


async def summarize_stage(
    *,
    lines: list[dict[str, str]],
    from_ts: float,
    to_ts: float,
    base_url: str | None = None,
    model: str | None = None,
) -> list[str]:
    base = (base_url or settings.ollama_base_url).rstrip("/")
    model_name = model or settings.ollama_model

    transcript_blob = "\n".join(
        f"- [{item.get('source_text', '')}] / [{item.get('translated_text', '')}]" for item in lines
    )
    system = (
        "你是同传会议的阶段总结助手。根据给定时间段的双语逐字稿，"
        "输出 3 到 6 条中文要点。保留专有名词原文。不要寒暄，不要开场白。"
        "每行一条要点，用 `- ` 开头。"
    )
    hint = glossary_hint()
    if hint:
        system += "\n" + hint
    user = (
        f"时间范围: {from_ts:.0f}s – {to_ts:.0f}s\n"
        f"逐字稿:\n{transcript_blob}\n\n请总结本阶段要点："
    )

    payload = {
        "model": model_name,
        "stream": False,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "options": {"temperature": 0.2},
    }

    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post(f"{base}/api/chat", json=payload)
        resp.raise_for_status()
        data = resp.json()
        content = (
            data.get("message", {}).get("content")
            or data.get("response")
            or ""
        )
        if not content:
            raise RuntimeError(f"Empty Ollama response: {data}")
        return _parse_bullets(content)
