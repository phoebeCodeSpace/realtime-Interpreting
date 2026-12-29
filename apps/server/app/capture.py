from __future__ import annotations

import asyncio
import logging
import shutil
import subprocess
import threading
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import numpy as np

from .config import settings

logger = logging.getLogger(__name__)

AudioSink = Callable[[bytes], Awaitable[None] | None]

NATIVE_HELPER_CANDIDATES = [
    Path(__file__).resolve().parents[1]
    / "native"
    / "SystemAudioCapture"
    / ".build"
    / "release"
    / "SystemAudioCapture",
    Path(__file__).resolve().parents[1] / "bin" / "SystemAudioCapture",
]


def list_input_devices() -> list[dict[str, Any]]:
    import sounddevice as sd

    devices = sd.query_devices()
    result: list[dict[str, Any]] = []
    for idx, dev in enumerate(devices):
        if int(dev.get("max_input_channels", 0)) <= 0:
            continue
        result.append(
            {
                "index": idx,
                "name": dev.get("name", ""),
                "max_input_channels": int(dev.get("max_input_channels", 0)),
                "default_samplerate": float(dev.get("default_samplerate", 0)),
            }
        )
    return result


def find_device_by_name(name: str) -> tuple[int, str] | None:
    import sounddevice as sd

    needle = name.strip().lower()
    devices = sd.query_devices()
    for idx, dev in enumerate(devices):
        if int(dev.get("max_input_channels", 0)) <= 0:
            continue
        label = str(dev.get("name", ""))
        if needle in label.lower():
            return idx, label
    return None


def resolve_native_helper() -> Path | None:
    for path in NATIVE_HELPER_CANDIDATES:
        if path.is_file() and os_access_executable(path):
            return path
    which = shutil.which("SystemAudioCapture")
    return Path(which) if which else None


def os_access_executable(path: Path) -> bool:
    import os

    return os.access(path, os.X_OK)


def resolve_microphone_device(preferred_name: str | None = None) -> tuple[int, str]:
    """Prefer built-in / named mic; never pick BlackHole for microphone mode."""
    import sounddevice as sd

    devices = sd.query_devices()
    preferred = (preferred_name or settings.device_name or "").strip().lower()
    candidates: list[tuple[int, str, int]] = []
    for idx, dev in enumerate(devices):
        if int(dev.get("max_input_channels", 0)) <= 0:
            continue
        label = str(dev.get("name", ""))
        lower = label.lower()
        if "blackhole" in lower:
            continue
        score = 0
        if preferred and preferred in lower:
            score += 100
        if "麦克风" in label or "microphone" in lower or "mic" in lower:
            score += 50
        if "macbook" in lower:
            score += 10
        candidates.append((score, idx, label))
    candidates.sort(key=lambda x: (-x[0], x[1]))
    if candidates and candidates[0][0] > 0:
        _, idx, label = candidates[0]
        return idx, label

    # Fallback: OS default input
    try:
        default = sd.default.device
        default_in = default[0] if isinstance(default, (list, tuple)) else default
        if default_in is not None and int(default_in) >= 0:
            idx = int(default_in)
            if idx < len(devices) and int(devices[idx].get("max_input_channels", 0)) > 0:
                label = str(devices[idx].get("name", f"device-{idx}"))
                if "blackhole" not in label.lower():
                    return idx, label
    except Exception as exc:  # noqa: BLE001
        logger.warning("default mic resolve failed: %s", exc)

    for idx, dev in enumerate(devices):
        if int(dev.get("max_input_channels", 0)) <= 0:
            continue
        label = str(dev.get("name", f"device-{idx}"))
        if "blackhole" in label.lower():
            continue
        return idx, label

    raise RuntimeError("未找到麦克风输入设备，请检查系统声音输入设置。")


def resolve_input_device(
    preferred_name: str | None = None,
    *,
    require_match: bool = True,
) -> tuple[int | None, str]:
    """Return (device_index, device_name). Prefer name substring match."""
    name = (preferred_name or settings.device_name or "BlackHole").strip()
    matched = find_device_by_name(name)
    if matched:
        return matched

    if require_match:
        raise RuntimeError(
            f"未找到系统音频设备 {name!r}。可用 ScreenCaptureKit 或安装 BlackHole。"
        )
    return resolve_microphone_device(preferred_name)


class SystemAudioCapture:
    """Capture microphone or system/meeting audio."""

    def __init__(
        self,
        *,
        loop: asyncio.AbstractEventLoop,
        on_audio: AudioSink,
        on_record: AudioSink | None = None,
        device_name: str | None = None,
        sample_rate: int | None = None,
        channels: int | None = None,
        block_duration_ms: int | None = None,
        audio_source: str | None = None,
    ) -> None:
        self._loop = loop
        self._on_audio = on_audio
        self._on_record = on_record
        self._device_name = device_name or settings.device_name
        self._sample_rate = sample_rate or settings.sample_rate
        self._channels = channels or settings.channels
        self._block_duration_ms = block_duration_ms or settings.block_duration_ms
        self._audio_source = (audio_source or settings.audio_source or "microphone").lower()
        self._stream: Any | None = None
        self._proc: subprocess.Popen[bytes] | None = None
        self._reader_thread: threading.Thread | None = None
        self._device_index: int | None = None
        self._resolved_name: str = ""
        self._running = False
        self._lock = threading.Lock()
        self._level_rms = 0.0

    @property
    def device_label(self) -> str:
        return self._resolved_name

    @property
    def level_rms(self) -> float:
        return self._level_rms

    def start(self) -> str:
        with self._lock:
            if self._running:
                return self._resolved_name

            if self._audio_source in {"microphone", "mic"}:
                return self._start_sounddevice(mode="microphone")

            helper = resolve_native_helper()
            if helper is not None:
                return self._start_sck(helper)
            return self._start_sounddevice(mode="system")

    def _start_sck(self, helper: Path) -> str:
        logger.info("Starting ScreenCaptureKit helper: %s", helper)
        self._proc = subprocess.Popen(
            [str(helper)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            bufsize=0,
        )
        self._running = True
        self._resolved_name = "ScreenCaptureKit (系统音频)"
        self._reader_thread = threading.Thread(target=self._read_sck_stdout, daemon=True)
        self._reader_thread.start()
        # Surface helper startup errors quickly
        threading.Thread(target=self._drain_sck_stderr, daemon=True).start()
        return self._resolved_name

    def _drain_sck_stderr(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        for line in iter(proc.stderr.readline, b""):
            text = line.decode("utf-8", errors="replace").rstrip()
            if text:
                logger.info("[SystemAudioCapture] %s", text)

    def _read_sck_stdout(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        # 100ms of 16k mono s16le = 3200 bytes
        chunk_bytes = max(3200, int(self._sample_rate * self._block_duration_ms / 1000) * 2)
        try:
            while self._running:
                payload = proc.stdout.read(chunk_bytes)
                if not payload:
                    if proc.poll() is not None:
                        break
                    continue
                samples = np.frombuffer(payload, dtype=np.int16).astype(np.float32) / 32768.0
                if samples.size:
                    self._level_rms = float(np.sqrt(np.mean(samples**2)))
                # Always archive PCM for export; only skip near-silence for ASR.
                self._dispatch(self._emit_record, payload)
                if self._level_rms < float(settings.silence_rms_threshold):
                    continue
                self._dispatch(self._emit, payload)
        finally:
            code = proc.poll()
            if code not in (None, 0) and self._running:
                logger.error("SystemAudioCapture helper exited with code %s", code)

    def _start_sounddevice(self, *, mode: str) -> str:
        import sounddevice as sd

        if mode == "microphone":
            self._device_index, self._resolved_name = resolve_microphone_device(self._device_name)
        else:
            self._device_index, self._resolved_name = resolve_input_device(
                self._device_name if self._device_name != "麦克风" else "BlackHole",
                require_match=True,
            )

        device_info = sd.query_devices(self._device_index)
        # macOS mics often return silence if opened at 16k; use native rate then resample.
        native_rate = int(float(device_info.get("default_samplerate") or 48000))
        open_rate = native_rate if mode == "microphone" else self._sample_rate
        open_channels = max(1, min(self._channels, int(device_info.get("max_input_channels") or 1)))

        def callback(indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
            if status:
                logger.debug("sounddevice status: %s", status)
            if not self._running:
                return
            mono = indata.mean(axis=1) if indata.ndim > 1 else indata.reshape(-1)
            mono = np.asarray(mono, dtype=np.float32)
            self._level_rms = float(np.sqrt(np.mean(np.square(mono)))) if mono.size else 0.0
            if open_rate != self._sample_rate and mono.size:
                duration = mono.shape[0] / float(open_rate)
                target_n = max(1, int(round(duration * self._sample_rate)))
                x_old = np.linspace(0.0, 1.0, num=mono.shape[0], endpoint=False)
                x_new = np.linspace(0.0, 1.0, num=target_n, endpoint=False)
                mono = np.interp(x_new, x_old, mono).astype(np.float32)
            pcm_i16 = (np.clip(mono, -1.0, 1.0) * 32767.0).astype(np.int16)
            payload = pcm_i16.tobytes()
            # Always archive PCM for export; only skip near-silence for ASR.
            self._dispatch(self._emit_record, payload)
            if self._level_rms < float(settings.silence_rms_threshold):
                return
            self._dispatch(self._emit, payload)

        blocksize = max(1, int(open_rate * self._block_duration_ms / 1000))
        try:
            self._stream = sd.InputStream(
                samplerate=open_rate,
                channels=open_channels,
                dtype="float32",
                device=self._device_index,
                blocksize=blocksize,
                callback=callback,
            )
            self._stream.start()
        except Exception as first_exc:
            logger.warning("Open at %s failed (%s); retry native %s", open_rate, first_exc, native_rate)
            open_rate = native_rate
            blocksize = max(1, int(open_rate * self._block_duration_ms / 1000))
            self._stream = sd.InputStream(
                samplerate=open_rate,
                channels=open_channels,
                dtype="float32",
                device=self._device_index,
                blocksize=blocksize,
                callback=callback,
            )
            self._stream.start()

        self._running = True
        logger.info(
            "Capture started (%s): device=%s index=%s open_rate=%s target_rate=%s",
            mode,
            self._resolved_name,
            self._device_index,
            open_rate,
            self._sample_rate,
        )
        return self._resolved_name

    def _dispatch(self, coro_factory: Callable[[bytes], Awaitable[None]], payload: bytes) -> None:
        fut = asyncio.run_coroutine_threadsafe(coro_factory(payload), self._loop)
        try:
            fut.result(timeout=1.0)
        except Exception as exc:  # noqa: BLE001
            logger.debug("audio dispatch failed: %s", exc)

    async def _emit(self, payload: bytes) -> None:
        result = self._on_audio(payload)
        if asyncio.iscoroutine(result) or isinstance(result, Awaitable):
            await result

    async def _emit_record(self, payload: bytes) -> None:
        if self._on_record is None:
            return
        result = self._on_record(payload)
        if asyncio.iscoroutine(result) or isinstance(result, Awaitable):
            await result

    def stop(self) -> None:
        with self._lock:
            self._running = False
            stream = self._stream
            self._stream = None
            proc = self._proc
            self._proc = None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception as exc:  # noqa: BLE001
                logger.warning("Error stopping capture stream: %s", exc)
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass
        logger.info("Capture stopped")
