from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="INTERP_", env_file=".env", extra="ignore")

    host: str = "127.0.0.1"
    port: int = 18787

    # Whisper / translation
    whisper_model: str = "medium"
    source_language: str = "en"  # Whisper lan code
    target_language: str = "zh"  # NLLB target
    backend: str = "auto"
    # Skip ASR on very short buffers; reduces silence hallucinations.
    audio_min_len: float = 0.4

    # Audio capture: microphone (default) | system (ScreenCaptureKit / BlackHole)
    sample_rate: int = 16000
    channels: int = 1
    block_duration_ms: int = 100
    audio_source: str = "microphone"
    device_name: str = "麦克风"
    # Drop near-silent PCM before ASR (still updates UI level meter).
    silence_rms_threshold: float = 0.004

    # Ollama summary + translation backfill
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:3b"
    summary_interval_sec: int = 60
    summary_min_lines: int = 2
    # If NLLB translation is still empty after this many seconds, use Ollama.
    translation_backfill_sec: float = 1.2
    translation_backfill_enabled: bool = True

    # CORS
    cors_origins: list[str] = ["http://127.0.0.1:5173", "http://localhost:5173"]


settings = Settings()
