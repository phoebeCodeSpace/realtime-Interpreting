from __future__ import annotations

import json
import logging
import re
import threading
import uuid
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "glossary.json"
_lock = threading.RLock()


def _empty() -> dict[str, Any]:
    return {"terms": []}


def _load() -> dict[str, Any]:
    if not _DATA_PATH.exists():
        return _empty()
    try:
        raw = json.loads(_DATA_PATH.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return _empty()
        terms = raw.get("terms")
        if not isinstance(terms, list):
            return _empty()
        cleaned: list[dict[str, str]] = []
        for item in terms:
            if not isinstance(item, dict):
                continue
            source = str(item.get("source") or "").strip()
            target = str(item.get("target") or "").strip()
            if not source or not target:
                continue
            tid = str(item.get("id") or "").strip() or str(uuid.uuid4())
            cleaned.append({"id": tid, "source": source, "target": target})
        return {"terms": cleaned}
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to load glossary: %s", exc)
        return _empty()


def _save(data: dict[str, Any]) -> None:
    _DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = _DATA_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(_DATA_PATH)


def list_terms() -> list[dict[str, str]]:
    with _lock:
        return list(_load()["terms"])


def add_term(source: str, target: str) -> dict[str, str]:
    src = (source or "").strip()
    tgt = (target or "").strip()
    if not src or not tgt:
        raise ValueError("原文和译文都不能为空")
    if len(src) > 120 or len(tgt) > 120:
        raise ValueError("术语过长（最多 120 字）")

    with _lock:
        data = _load()
        for existing in data["terms"]:
            if existing["source"].casefold() == src.casefold():
                existing["target"] = tgt
                _save(data)
                return existing
        term = {"id": str(uuid.uuid4()), "source": src, "target": tgt}
        data["terms"].append(term)
        _save(data)
        return term


def delete_term(term_id: str) -> bool:
    tid = (term_id or "").strip()
    if not tid:
        return False
    with _lock:
        data = _load()
        before = len(data["terms"])
        data["terms"] = [t for t in data["terms"] if t.get("id") != tid]
        if len(data["terms"]) == before:
            return False
        _save(data)
        return True


def asr_prompt(limit: int = 40) -> str | None:
    """Build Whisper static_init_prompt from source terms (proper nouns / hotwords)."""
    terms = list_terms()
    if not terms:
        return None
    sources = [t["source"] for t in terms[:limit]]
    # Whisper prompt should look like natural text in the spoken language.
    joined = ", ".join(sources)
    return f"Terminology: {joined}."


def glossary_hint(limit: int = 30) -> str:
    """Compact glossary block for LLM system prompts."""
    terms = list_terms()
    if not terms:
        return ""
    lines = [f"- {t['source']} → {t['target']}" for t in terms[:limit]]
    return "Preferred terminology:\n" + "\n".join(lines)


def apply_glossary(text: str) -> str:
    """Replace known source terms with preferred target wording in translated text."""
    cleaned = text or ""
    if not cleaned:
        return cleaned
    terms = list_terms()
    if not terms:
        return cleaned

    # Longer sources first to avoid partial clobbering.
    ordered = sorted(terms, key=lambda t: len(t["source"]), reverse=True)
    out = cleaned
    for term in ordered:
        source = term["source"]
        target = term["target"]
        # Skip empty / no-op pairs (source may still help ASR prompt).
        if not source or source == target:
            continue
        if re.search(r"[A-Za-z0-9]", source):
            pattern = re.compile(rf"(?<![A-Za-z0-9]){re.escape(source)}(?![A-Za-z0-9])", re.IGNORECASE)
            out = pattern.sub(target, out)
        else:
            out = out.replace(source, target)
    return out
