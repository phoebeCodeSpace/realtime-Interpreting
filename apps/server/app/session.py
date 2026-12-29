from __future__ import annotations

import asyncio
import io
import logging
import re
import time
import uuid
import wave
from collections import deque
from pathlib import Path
from typing import Any, BinaryIO

from fastapi import WebSocket

from .asr import AsrEngine, normalize_front_data
from .capture import (
    SystemAudioCapture,
    find_device_by_name,
    list_input_devices,
    resolve_native_helper,
)
from .config import settings
from .glossary import apply_glossary
from .summarizer import check_ollama, summarize_stage, translate_text

logger = logging.getLogger(__name__)

RECORDINGS_DIR = Path(__file__).resolve().parents[1] / "data" / "recordings"

_HALLUCINATION_RE = re.compile(
    r"\[?\s*BLANK[_\s-]*AUDIO\s*\]?"
    r"|\[?\s*BLANK_?\s*\]?"
    r"|\[?\s*inaudible\s*\]?"
    r"|\(\s*speaking(?:\s+in)?\s+foreign\s+language\s*\)"
    r"|\(\s*music\s*\)"
    r"|\(\s*silence\s*\)"
    r"|在外国语中说话"
    r"|空白音频"
    r"|听不清",
    re.IGNORECASE,
)
_REPEAT_RE = re.compile(r"\b((\w+)(?:\s+\w+){0,4})\s+(?:\1(?:\s+|$)){2,}", re.IGNORECASE)
# Keep end punctuation attached; split on 。！？… ! ? and . (not decimals).
_SENTENCE_RE = re.compile(
    r".+?(?:"
    r"[。！？…]+|"
    r"[!?]+|"
    r"\.(?!\d)(?=\s|$|[\"'”’）」』》\]])"
    r")"
    r"|.+$",
    re.DOTALL,
)


def _clean_asr_text(text: str) -> str:
    cleaned = _HALLUCINATION_RE.sub(" ", text or "")
    # Collapse obvious stutter loops like "the date of the date of the date of"
    for _ in range(3):
        nxt = _REPEAT_RE.sub(r"\1 ", cleaned)
        if nxt == cleaned:
            break
        cleaned = nxt
    # Keep sentence-ending punctuation so downstream 分句 can work.
    return re.sub(r"\s+", " ", cleaned).strip(" ,;:-")


def _split_sentences(text: str) -> list[str]:
    cleaned = (text or "").strip()
    if not cleaned:
        return []
    parts = [p.strip() for p in _SENTENCE_RE.findall(cleaned) if p and p.strip()]
    return parts if parts else [cleaned]


def _parse_ts(value: Any) -> float | None:
    """Parse WhisperLiveKit start/end (float seconds or H:MM:SS.cc string)."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    try:
        return float(text)
    except ValueError:
        pass
    match = re.match(r"^(?:(\d+):)?(\d+):(\d+)(?:\.(\d+))?$", text)
    if not match:
        return None
    hours = int(match.group(1) or 0)
    minutes = int(match.group(2))
    seconds = int(match.group(3))
    frac = match.group(4) or "0"
    frac_val = int(frac) / (10 ** len(frac))
    return hours * 3600 + minutes * 60 + seconds + frac_val


def _line_translation(line: dict[str, Any]) -> str:
    tr = line.get("translation")
    if tr is None:
        return ""
    if isinstance(tr, dict):
        raw = _clean_asr_text(str(tr.get("text") or ""))
    else:
        raw = _clean_asr_text(str(tr))
    return apply_glossary(raw)


def _pair_sentences(
    source: str,
    translation: str,
    *,
    start: float | None = None,
    end: float | None = None,
) -> list[dict[str, Any]]:
    """Split source into sentence rows; attach translation only when aligned.

    Always 分句 on the source side. Translations are applied when sentence
    counts match (or the source is a single sentence). A mismatched multi-
    sentence blob is left empty so per-sentence Ollama backfill can fill in
    — avoids dumping the whole Chinese string onto the first English sentence.
    """
    src = (source or "").strip()
    tgt = (translation or "").strip()
    if not src and not tgt:
        return []

    src_sents = _split_sentences(src)
    if not src_sents and tgt:
        src_sents = [""]
    tgt_sents = _split_sentences(tgt)

    rows: list[dict[str, Any]]
    if src_sents and tgt_sents and len(src_sents) == len(tgt_sents):
        rows = [
            {"source_text": s, "translated_text": t}
            for s, t in zip(src_sents, tgt_sents, strict=True)
        ]
    elif len(src_sents) == 1:
        rows = [{"source_text": src_sents[0] if src_sents else "", "translated_text": tgt}]
    elif not src_sents:
        rows = [{"source_text": "", "translated_text": tgt}]
    else:
        # Source 已分句，译文句数对不齐 → 先留空，等对齐或 backfill
        rows = [{"source_text": s, "translated_text": ""} for s in src_sents]

    n = len(rows)
    if start is None:
        for row in rows:
            row["ts"] = None
        return rows
    if end is None or end <= start or n == 1:
        for row in rows:
            row["ts"] = start
        return rows
    weights = [
        max(1, len(row["source_text"] or row["translated_text"] or " "))
        for row in rows
    ]
    total = float(sum(weights))
    acc = 0.0
    span = end - start
    for row, weight in zip(rows, weights, strict=True):
        row["ts"] = start + span * (acc / total)
        acc += weight
    return rows


class SessionManager:
    def __init__(self, asr: AsrEngine) -> None:
        self.asr = asr
        self._clients: set[WebSocket] = set()
        self._lock = asyncio.Lock()

        self.capturing = False
        self.asr_running = False
        self.ollama_ok = False
        self.last_error: str | None = None
        self.device_label: str = ""
        self.summary_interval_sec = settings.summary_interval_sec
        self.ollama_model = settings.ollama_model
        self.source_language = settings.source_language
        self.target_language = settings.target_language
        self.audio_source = settings.audio_source

        self._capture: SystemAudioCapture | None = None
        self._processor: Any | None = None
        self._results_task: asyncio.Task[None] | None = None
        self._summary_task: asyncio.Task[None] | None = None
        self._backfill_task: asyncio.Task[None] | None = None
        self._asr_boot_task: asyncio.Task[None] | None = None
        self._audio_buffer: deque[bytes] = deque(maxlen=200)  # ~20s at 100ms chunks
        self._line_snapshots: list[dict[str, Any]] = []
        self._line_seen_at: dict[int, float] = {}
        self._backfill_inflight: set[int] = set()
        self._pending_finals: list[dict[str, Any]] = []
        self._stage_started_at: float | None = None
        self._session_started_at: float | None = None
        self._recording_path: Path | None = None
        self._recording_fp: BinaryIO | None = None
        self._recording_bytes = 0
        self._recording_available = False

    async def register(self, ws: WebSocket) -> None:
        await ws.accept()
        self._clients.add(ws)
        await self._send_one(ws, {"type": "status", **self.status_payload()})

    def unregister(self, ws: WebSocket) -> None:
        self._clients.discard(ws)

    def status_payload(self) -> dict[str, Any]:
        return {
            "capturing": self.capturing,
            "asr": self.asr_running and self.asr.ready,
            "ollama": self.ollama_ok,
            "error": self.last_error,
            "device": self.device_label,
            "source_language": self.source_language,
            "target_language": self.target_language,
            "summary_interval_sec": self.summary_interval_sec,
            "ollama_model": self.ollama_model,
            "whisper_model": settings.whisper_model,
            "audio_source": self.audio_source,
            "recording_available": self._recording_available or self._recording_bytes > 0,
            "recording_bytes": self._recording_bytes,
        }

    async def broadcast(self, message: dict[str, Any]) -> None:
        dead: list[WebSocket] = []
        for ws in list(self._clients):
            try:
                await ws.send_json(message)
            except Exception:  # noqa: BLE001
                dead.append(ws)
        for ws in dead:
            self._clients.discard(ws)

    async def _send_one(self, ws: WebSocket, message: dict[str, Any]) -> None:
        await ws.send_json(message)

    async def refresh_health(self) -> dict[str, Any]:
        ollama = await check_ollama(model=self.ollama_model)
        self.ollama_ok = bool(ollama.get("ok")) and bool(ollama.get("has_model"))
        devices = []
        device_error = None
        blackhole = None
        try:
            devices, blackhole = await asyncio.to_thread(
                lambda: (list_input_devices(), find_device_by_name(settings.device_name))
            )
        except Exception as exc:  # noqa: BLE001
            device_error = str(exc)
        helper = resolve_native_helper()
        return {
            "asr_ready": self.asr.ready,
            "asr_error": self.asr.init_error,
            "ollama": ollama,
            "devices": devices,
            "device_error": device_error,
            "system_audio_helper": {
                "ok": helper is not None,
                "path": str(helper) if helper else None,
                "hint": None
                if helper
                else "未找到 ScreenCaptureKit 助手，请先编译 apps/server/native/SystemAudioCapture",
            },
            "blackhole": (
                {"ok": True, "index": blackhole[0], "name": blackhole[1]}
                if blackhole
                else {
                    "ok": False,
                    "hint": "BlackHole 可选；优先使用 ScreenCaptureKit 采会议声",
                }
            ),
            "audio_level_rms": getattr(self._capture, "level_rms", 0.0) if self._capture else 0.0,
            "session": self.status_payload(),
        }

    async def start(
        self,
        *,
        source_language: str | None = None,
        target_language: str | None = None,
        summary_interval_sec: int | None = None,
        ollama_model: str | None = None,
        device_name: str | None = None,
        audio_source: str | None = None,
    ) -> dict[str, Any]:
        async with self._lock:
            if self.capturing:
                return {"ok": True, "already_running": True, **self.status_payload()}

            self.last_error = None
            if source_language:
                self.source_language = source_language
            if target_language:
                self.target_language = target_language
            if summary_interval_sec:
                self.summary_interval_sec = max(15, int(summary_interval_sec))
            if ollama_model:
                self.ollama_model = ollama_model
            if audio_source:
                self.audio_source = audio_source

            ollama = await check_ollama(model=self.ollama_model)
            self.ollama_ok = bool(ollama.get("ok")) and bool(ollama.get("has_model"))
            if not ollama.get("ok"):
                await self.broadcast(
                    {
                        "type": "status",
                        **self.status_payload(),
                        "error": f"Ollama 不可用: {ollama.get('error')}",
                    }
                )
            elif not ollama.get("has_model"):
                await self.broadcast(
                    {
                        "type": "status",
                        **self.status_payload(),
                        "error": f"Ollama 未找到模型 {self.ollama_model}，请先 ollama pull",
                    }
                )

            loop = asyncio.get_running_loop()
            self._line_snapshots.clear()
            self._line_seen_at.clear()
            self._backfill_inflight.clear()
            self._pending_finals.clear()
            self._audio_buffer.clear()
            now = time.time()
            self._session_started_at = now
            self._stage_started_at = now
            self._open_recording()

            async def on_audio(chunk: bytes) -> None:
                # Keep a short preroll while ASR boots; feed live once ready.
                if self._processor is None:
                    self._audio_buffer.append(chunk)
                    return
                await self._processor.process_audio(chunk)

            async def on_record(chunk: bytes) -> None:
                self._append_recording(chunk)

            self._capture = SystemAudioCapture(
                loop=loop,
                on_audio=on_audio,
                on_record=on_record,
                device_name=device_name or settings.device_name,
                audio_source=self.audio_source,
            )
            try:
                self.device_label = self._capture.start()
            except Exception as exc:  # noqa: BLE001
                self.last_error = f"音频采集失败: {exc}"
                logger.exception("Capture start failed")
                self._capture = None
                self._close_recording(keep_file=False)
                self.capturing = False
                await self.broadcast({"type": "status", **self.status_payload()})
                raise

            self.capturing = True
            self.asr_running = False
            self.last_error = "ASR 模型加载中（可先看音量是否跳动）…"
            self._summary_task = asyncio.create_task(self._summary_loop(), name="summary-loop")
            if settings.translation_backfill_enabled:
                self._backfill_task = asyncio.create_task(
                    self._translation_backfill_loop(),
                    name="translation-backfill",
                )
            self._asr_boot_task = asyncio.create_task(
                self._boot_asr(device_name=device_name),
                name="asr-boot",
            )
            await self.broadcast({"type": "status", **self.status_payload()})
            return {"ok": True, **self.status_payload()}

    async def _boot_asr(self, *, device_name: str | None = None) -> None:
        try:
            await asyncio.to_thread(
                self.asr.ensure_started,
                source_language=self.source_language,
                target_language=self.target_language,
            )
            processor = await asyncio.to_thread(self.asr.create_processor)
            results = await processor.create_tasks()
            # Flush preroll then switch to live.
            preroll = list(self._audio_buffer)
            self._audio_buffer.clear()
            self._processor = processor
            for chunk in preroll:
                await processor.process_audio(chunk)
            self.asr_running = True
            self.last_error = None
            self._results_task = asyncio.create_task(self._consume_results(results), name="asr-results")
            await self.broadcast({"type": "status", **self.status_payload()})
            logger.info("ASR attached; flushed %s preroll chunks", len(preroll))
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"ASR 启动失败: {exc}"
            logger.exception("ASR boot failed")
            await self.broadcast({"type": "status", **self.status_payload()})

    async def stop(self) -> dict[str, Any]:
        async with self._lock:
            if not self.capturing and self._processor is None:
                return {"ok": True, "already_stopped": True, **self.status_payload()}

            if self._capture is not None:
                self._capture.stop()
                self._capture = None
            self._close_recording()

            if self._asr_boot_task is not None:
                self._asr_boot_task.cancel()
                try:
                    await self._asr_boot_task
                except asyncio.CancelledError:
                    pass
                self._asr_boot_task = None

            # Signal end-of-audio to WhisperLiveKit
            if self._processor is not None:
                try:
                    await self._processor.process_audio(b"")
                except Exception as exc:  # noqa: BLE001
                    logger.debug("EOF audio signal failed: %s", exc)

            if self._results_task is not None:
                try:
                    await asyncio.wait_for(self._results_task, timeout=10)
                except Exception:  # noqa: BLE001
                    self._results_task.cancel()
                self._results_task = None

            if self._summary_task is not None:
                self._summary_task.cancel()
                try:
                    await self._summary_task
                except asyncio.CancelledError:
                    pass
                self._summary_task = None

            if self._backfill_task is not None:
                self._backfill_task.cancel()
                try:
                    await self._backfill_task
                except asyncio.CancelledError:
                    pass
                self._backfill_task = None
                self._backfill_inflight.clear()

            # Flush remaining buffered finals into a last summary
            try:
                await self._emit_summary(force=True)
            except Exception as exc:  # noqa: BLE001
                logger.warning("Final summary failed: %s", exc)

            await self._cleanup_processor()
            self.capturing = False
            self.asr_running = False
            await self.broadcast({"type": "status", **self.status_payload()})
            return {"ok": True, **self.status_payload()}

    async def _cleanup_processor(self) -> None:
        if self._processor is not None:
            try:
                await self._processor.cleanup()
            except Exception as exc:  # noqa: BLE001
                logger.debug("processor cleanup: %s", exc)
            self._processor = None

    def _open_recording(self) -> None:
        self._close_recording(keep_file=False)
        RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        path = RECORDINGS_DIR / f"recording-{stamp}.pcm"
        self._recording_path = path
        self._recording_fp = path.open("wb")
        self._recording_bytes = 0
        self._recording_available = False
        logger.info("Recording to %s", path)

    def _append_recording(self, chunk: bytes) -> None:
        fp = self._recording_fp
        if fp is None or not chunk:
            return
        try:
            fp.write(chunk)
            self._recording_bytes += len(chunk)
            if self._recording_bytes > 0:
                self._recording_available = True
        except Exception as exc:  # noqa: BLE001
            logger.warning("Recording write failed: %s", exc)

    def _close_recording(self, *, keep_file: bool = True) -> None:
        fp = self._recording_fp
        self._recording_fp = None
        if fp is not None:
            try:
                fp.flush()
                fp.close()
            except Exception as exc:  # noqa: BLE001
                logger.debug("Recording close failed: %s", exc)
        if keep_file:
            self._recording_available = bool(
                self._recording_path
                and self._recording_path.exists()
                and self._recording_bytes > 0
            )
            return
        if self._recording_path and self._recording_path.exists():
            try:
                self._recording_path.unlink()
            except Exception:  # noqa: BLE001
                pass
        self._recording_path = None
        self._recording_bytes = 0
        self._recording_available = False

    def export_recording_wav(self) -> tuple[bytes, str] | None:
        """Return (wav_bytes, filename) for the latest session recording."""
        path = self._recording_path
        if path is None:
            return None
        # Flush live writer so partial export during capture works.
        fp = self._recording_fp
        if fp is not None:
            try:
                fp.flush()
            except Exception:  # noqa: BLE001
                pass
        if not path.exists() or self._recording_bytes <= 0:
            return None
        pcm = path.read_bytes()
        if not pcm:
            return None
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(max(1, settings.channels))
            wf.setsampwidth(2)
            wf.setframerate(settings.sample_rate)
            wf.writeframes(pcm)
        name = path.with_suffix(".wav").name
        return buf.getvalue(), name

    async def _consume_results(self, results: Any) -> None:
        try:
            async for response in results:
                data = normalize_front_data(response)
                status = data.get("status")
                if status == "error":
                    self.last_error = str(data.get("error") or data.get("message") or "ASR error")
                    await self.broadcast({"type": "status", **self.status_payload()})
                    continue
                await self._handle_front_data(data)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            self.last_error = f"ASR 结果流异常: {exc}"
            logger.exception("ASR results stream failed")
            await self.broadcast({"type": "status", **self.status_payload()})
        finally:
            self.asr_running = False

    def _fallback_ts(self) -> float:
        now = time.time()
        return now - (self._session_started_at or now)

    async def _handle_front_data(self, data: dict[str, Any]) -> None:
        # Prefer full snapshot when present; otherwise append diffs.
        if "lines" in data:
            raw_lines = data.get("lines") or []
            parsed: list[dict[str, Any]] = []
            for line in raw_lines:
                if not isinstance(line, dict):
                    continue
                if line.get("speaker") == -2:
                    continue
                text = _clean_asr_text(str(line.get("text") or line.get("transcription") or ""))
                translation = _line_translation(line)
                if not text and not translation:
                    continue
                start = _parse_ts(line.get("start"))
                end = _parse_ts(line.get("end"))
                parsed.extend(
                    _pair_sentences(text, translation, start=start, end=end)
                )
            await self._sync_lines(parsed)
        else:
            for line in data.get("new_lines") or []:
                if not isinstance(line, dict):
                    continue
                if line.get("speaker") == -2:
                    continue
                text = _clean_asr_text(str(line.get("text") or line.get("transcription") or ""))
                translation = _line_translation(line)
                if not text and not translation:
                    continue
                start = _parse_ts(line.get("start"))
                end = _parse_ts(line.get("end"))
                for parsed_line in _pair_sentences(text, translation, start=start, end=end):
                    if parsed_line.get("ts") is None:
                        parsed_line["ts"] = self._fallback_ts()
                    idx = len(self._line_snapshots)
                    self._line_snapshots.append(parsed_line)
                    self._line_seen_at[idx] = time.time()
                    await self._emit_line(idx, parsed_line, is_final=True)
                    self._pending_finals.append(
                        {
                            "id": f"line-{idx}",
                            "source_text": parsed_line["source_text"],
                            "translated_text": parsed_line["translated_text"],
                        }
                    )

        buffer_text = _clean_asr_text(str(data.get("buffer_transcription") or ""))
        buffer_translation = apply_glossary(
            _clean_asr_text(str(data.get("buffer_translation") or ""))
        )
        rel_ts = self._fallback_ts()
        if buffer_text or buffer_translation:
            # Interim may still be multi-sentence; keep as one WS message —
            # the web UI splits for display and stamps each pair with ts.
            await self.broadcast(
                {
                    "type": "transcript",
                    "id": "interim",
                    "source_text": buffer_text,
                    "translated_text": buffer_translation,
                    "is_final": False,
                    "ts": rel_ts,
                }
            )

    async def _sync_lines(self, parsed: list[dict[str, Any]]) -> None:
        # Update existing indices in place; append new ones.
        # Preserve the first assigned sentence timestamp across refinements.
        now = time.time()
        for idx, line in enumerate(parsed):
            if idx < len(self._line_snapshots):
                prev = self._line_snapshots[idx]
                incoming_tr = (line.get("translated_text") or "").strip()
                prev_tr = (prev.get("translated_text") or "").strip()
                # Never clobber a filled translation with an empty NLLB lag update.
                merged_tr = incoming_tr or prev_tr
                merged = {
                    "source_text": line.get("source_text", ""),
                    "translated_text": merged_tr,
                    "ts": prev.get("ts")
                    if prev.get("ts") is not None
                    else line.get("ts")
                    if line.get("ts") is not None
                    else self._fallback_ts(),
                }
                if (
                    prev.get("source_text") == merged["source_text"]
                    and prev.get("translated_text") == merged["translated_text"]
                    and prev.get("ts") == merged["ts"]
                ):
                    continue
                # Source changed without translation → reset backfill clock.
                if prev.get("source_text") != merged["source_text"] and not merged_tr:
                    self._line_seen_at[idx] = now
                self._line_snapshots[idx] = merged
                self._refresh_pending(idx, merged)
                await self._emit_line(idx, merged, is_final=True)
            else:
                if line.get("ts") is None:
                    line = {**line, "ts": self._fallback_ts()}
                self._line_snapshots.append(line)
                self._line_seen_at[idx] = now
                await self._emit_line(idx, line, is_final=True)
                self._pending_finals.append(
                    {
                        "id": f"line-{idx}",
                        "source_text": line["source_text"],
                        "translated_text": line["translated_text"],
                    }
                )

    def _refresh_pending(self, idx: int, line: dict[str, Any]) -> None:
        line_id = f"line-{idx}"
        for item in self._pending_finals:
            if item.get("id") == line_id:
                item["source_text"] = line.get("source_text", "")
                item["translated_text"] = line.get("translated_text", "")
                return

    async def _translation_backfill_loop(self) -> None:
        """Fill empty translations via Ollama when NLLB falls behind."""
        try:
            while True:
                await asyncio.sleep(0.6)
                if not self.capturing or not settings.translation_backfill_enabled:
                    continue
                delay = max(0.4, float(settings.translation_backfill_sec))
                now = time.time()
                candidates: list[int] = []
                for idx, row in enumerate(self._line_snapshots):
                    src = (row.get("source_text") or "").strip()
                    tr = (row.get("translated_text") or "").strip()
                    if not src or tr:
                        continue
                    if idx in self._backfill_inflight:
                        continue
                    seen = self._line_seen_at.get(idx, now)
                    if now - seen < delay:
                        continue
                    candidates.append(idx)
                # Newest speech first — users care about the live tail.
                for idx in reversed(candidates[-4:]):
                    self._backfill_inflight.add(idx)
                    asyncio.create_task(
                        self._backfill_one(idx),
                        name=f"backfill-{idx}",
                    )
        except asyncio.CancelledError:
            raise

    async def _backfill_one(self, idx: int) -> None:
        try:
            if idx >= len(self._line_snapshots):
                return
            row = self._line_snapshots[idx]
            src = (row.get("source_text") or "").strip()
            if not src or (row.get("translated_text") or "").strip():
                return
            try:
                translated = await translate_text(
                    src,
                    source_language=self.source_language,
                    target_language=self.target_language,
                    model=self.ollama_model,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("Ollama translation backfill failed for line-%s: %s", idx, exc)
                self.ollama_ok = False
                return

            translated = apply_glossary(_clean_asr_text(translated))
            if not translated:
                return
            if idx >= len(self._line_snapshots):
                return
            current = self._line_snapshots[idx]
            # Source moved on while we translated — skip stale result.
            if (current.get("source_text") or "").strip() != src:
                return
            if (current.get("translated_text") or "").strip():
                return
            merged = {
                "source_text": current.get("source_text", ""),
                "translated_text": translated,
                "ts": current.get("ts"),
            }
            self._line_snapshots[idx] = merged
            self._refresh_pending(idx, merged)
            self.ollama_ok = True
            await self._emit_line(idx, merged, is_final=True)
            logger.info("Backfilled translation for line-%s (%s chars)", idx, len(translated))
        finally:
            self._backfill_inflight.discard(idx)

    async def _emit_line(self, idx: int, line: dict[str, Any], *, is_final: bool) -> None:
        rel_ts = line.get("ts")
        if rel_ts is None:
            rel_ts = self._fallback_ts()
        await self.broadcast(
            {
                "type": "transcript",
                "id": f"line-{idx}",
                "source_text": line.get("source_text", ""),
                "translated_text": line.get("translated_text", ""),
                "is_final": is_final,
                "ts": float(rel_ts),
            }
        )

    async def _summary_loop(self) -> None:
        try:
            while True:
                await asyncio.sleep(max(5, self.summary_interval_sec))
                await self._emit_summary(force=False)
        except asyncio.CancelledError:
            raise

    async def _emit_summary(self, *, force: bool) -> None:
        if not self._pending_finals:
            return
        if not force and len(self._pending_finals) < settings.summary_min_lines:
            return

        batch = list(self._pending_finals)
        self._pending_finals.clear()
        from_ts = self._stage_started_at or time.time()
        to_ts = time.time()
        self._stage_started_at = to_ts

        # Relative timestamps for UI
        session_start = self._session_started_at or from_ts
        rel_from = max(0.0, from_ts - session_start)
        rel_to = max(rel_from, to_ts - session_start)

        try:
            bullets = await summarize_stage(
                lines=[
                    {
                        "source_text": x.get("source_text", ""),
                        "translated_text": x.get("translated_text", ""),
                    }
                    for x in batch
                ],
                from_ts=rel_from,
                to_ts=rel_to,
                model=self.ollama_model,
            )
            self.ollama_ok = True
            await self.broadcast(
                {
                    "type": "summary",
                    "id": str(uuid.uuid4()),
                    "from_ts": rel_from,
                    "to_ts": rel_to,
                    "bullets": bullets,
                }
            )
        except Exception as exc:  # noqa: BLE001
            self.ollama_ok = False
            err = str(exc)
            self.last_error = f"Ollama 不可用: {err}"
            logger.warning("Summary failed: %s", err)
            # Put lines back so a later retry can include them if desired
            self._pending_finals = batch + self._pending_finals
            await self.broadcast({"type": "status", **self.status_payload()})
