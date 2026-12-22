from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import List


def _load_dotenv_once() -> None:
    """Load key=value pairs from project root .env without overwriting existing env vars."""
    root = Path(__file__).resolve().parents[1]
    env_path = root / ".env"
    if not env_path.is_file():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[7:].strip()
            if "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip()
            if not key:
                continue
            if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                val = val[1:-1]
            os.environ.setdefault(key, val)
    except Exception:
        pass


_load_dotenv_once()

DEFAULT_INSECURE_JWT_SECRET = "dev-insecure-change-me-in-env-klh-ai-tutor-32chars"


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    # Security
    jwt_secret: str = field(
        default_factory=lambda: os.getenv("JWT_SECRET", "").strip()
    )
    jwt_algorithm: str = field(
        default_factory=lambda: os.getenv("JWT_ALGORITHM", "HS256").strip().upper() or "HS256"
    )
    jwt_issuer: str = field(
        default_factory=lambda: os.getenv("JWT_ISSUER", "klh-ai-tutor").strip() or "klh-ai-tutor"
    )
    jwt_audience: str = field(
        default_factory=lambda: os.getenv("JWT_AUDIENCE", "klh-ai-tutor-api").strip() or "klh-ai-tutor-api"
    )
    jwt_leeway_seconds: int = field(
        default_factory=lambda: max(0, int(os.getenv("JWT_LEEWAY_SECONDS", "5")))
    )
    access_token_expire_minutes: int = field(
        default_factory=lambda: max(1, int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "15")))
    )
    refresh_token_expire_days: int = field(
        default_factory=lambda: max(1, int(os.getenv("REFRESH_TOKEN_EXPIRE_DAYS", "7")))
    )
    cookie_secure: bool = field(default_factory=lambda: _env_bool("COOKIE_SECURE", False))
    auth_rate_limit_max_attempts: int = field(
        default_factory=lambda: max(1, int(os.getenv("AUTH_RATE_LIMIT_MAX_ATTEMPTS", "10")))
    )
    auth_rate_limit_window_seconds: int = field(
        default_factory=lambda: max(10, int(os.getenv("AUTH_RATE_LIMIT_WINDOW_SECONDS", "300")))
    )

    # Cloud LLMs
    gemini_api_key: str = field(default_factory=lambda: os.getenv("GEMINI_API_KEY", "").strip())
    gemini_model: str = field(default_factory=lambda: os.getenv("GEMINI_MODEL", "gemini-flash-lite-latest"))
    groq_api_key: str = field(default_factory=lambda: os.getenv("GROQ_API_KEY", "").strip())
    groq_model: str = field(
        default_factory=lambda: os.getenv("GROQ_MODEL", "qwen/qwen3.8-27b")
    )
    cloud_enabled: bool = field(default_factory=lambda: _env_bool("CLOUD_ENABLED", True))
    llm_timeout_seconds: float = field(
        default_factory=lambda: float(os.getenv("LLM_TIMEOUT_SECONDS", "25"))
    )

    # Offline LLM
    ollama_url: str = field(default_factory=lambda: os.getenv("OLLAMA_URL", "http://ollama:11434"))
    ollama_model: str = field(default_factory=lambda: os.getenv("OLLAMA_MODEL", "qwen2.5:3b"))
    ollama_vision_model: str = field(
        default_factory=lambda: os.getenv("OLLAMA_VISION_MODEL", "llava:7b")
    )

    # RAG
    embedding_model: str = field(
        default_factory=lambda: os.getenv("EMBEDDING_MODEL", "all-MiniLM-L6-v2")
    )
    chunk_size_words: int = field(default_factory=lambda: int(os.getenv("CHUNK_SIZE_WORDS", "300")))
    chunk_overlap_words: int = field(
        default_factory=lambda: int(os.getenv("CHUNK_OVERLAP_WORDS", "60"))
    )
    rag_top_k: int = field(default_factory=lambda: int(os.getenv("RAG_TOP_K", "5")))
    rag_min_score: float = field(default_factory=lambda: float(os.getenv("RAG_MIN_SCORE", "0.22")))

    # TTS / STT
    tts_online_provider: str = field(
        default_factory=lambda: os.getenv("TTS_ONLINE_PROVIDER", "edge-tts")
    )
    tts_online_voice: str = field(
        default_factory=lambda: os.getenv("TTS_ONLINE_VOICE", "en-IN-NeerjaNeural")
    )
    tts_offline_engine: str = field(default_factory=lambda: os.getenv("TTS_OFFLINE_ENGINE", "piper"))
    piper_model_path: str = field(
        default_factory=lambda: os.getenv("PIPER_MODEL_PATH", "/opt/piper/en_US-lessac-medium.onnx")
    )
    whisper_model: str = field(default_factory=lambda: os.getenv("WHISPER_MODEL", "tiny"))

    # Storage & paths
    mongo_uri: str = field(default_factory=lambda: os.getenv("MONGO_URI", "mongodb://mongodb:27017"))
    mongo_db: str = field(default_factory=lambda: os.getenv("MONGO_DB", "klh_ai_tutor"))
    chroma_url: str = field(default_factory=lambda: os.getenv("CHROMA_URL", "http://chromadb:8000"))
    courses_dir: str = field(default_factory=lambda: os.getenv("COURSES_DIR", "/courses"))
    prompts_dir: str = field(default_factory=lambda: os.getenv("PROMPTS_DIR", "/prompts"))
    media_dir: str = field(default_factory=lambda: os.getenv("MEDIA_DIR", "/media"))

    # Service URLs
    auth_service_url: str = field(
        default_factory=lambda: os.getenv("AUTH_SERVICE_URL", "http://auth:8001")
    )
    rag_service_url: str = field(
        default_factory=lambda: os.getenv("RAG_SERVICE_URL", "http://rag:8002")
    )
    teach_service_url: str = field(
        default_factory=lambda: os.getenv("TEACH_SERVICE_URL", "http://teach:8003")
    )
    tts_service_url: str = field(
        default_factory=lambda: os.getenv("TTS_SERVICE_URL", "http://tts:8004")
    )
    practice_service_url: str = field(
        default_factory=lambda: os.getenv("PRACTICE_SERVICE_URL", "http://practice:8005")
    )
    web_service_url: str = field(default_factory=lambda: os.getenv("WEB_SERVICE_URL", "http://web:80"))

    # Guardrails
    max_upload_mb: int = field(default_factory=lambda: int(os.getenv("MAX_UPLOAD_MB", "15")))
    max_source_upload_mb: int = field(
        default_factory=lambda: int(os.getenv("MAX_SOURCE_UPLOAD_MB", "25"))
    )

    # Cost tracing
    gemini_input_cost_per_1m: float = field(
        default_factory=lambda: float(os.getenv("GEMINI_INPUT_COST_PER_1M", "0.0"))
    )
    gemini_output_cost_per_1m: float = field(
        default_factory=lambda: float(os.getenv("GEMINI_OUTPUT_COST_PER_1M", "0.0"))
    )
    groq_input_cost_per_1m: float = field(
        default_factory=lambda: float(os.getenv("GROQ_INPUT_COST_PER_1M", "0.0"))
    )
    groq_output_cost_per_1m: float = field(
        default_factory=lambda: float(os.getenv("GROQ_OUTPUT_COST_PER_1M", "0.0"))
    )

    # CORS
    cors_origins: List[str] = field(
        default_factory=lambda: [
            o.strip() for o in os.getenv("CORS_ORIGINS", "*").split(",") if o.strip()
        ]
    )


def get_settings() -> Settings:
    """Return a fresh Settings snapshot reflecting current environment variables."""
    return Settings()
