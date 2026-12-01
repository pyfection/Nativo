from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings loaded from environment variables (or .env file)."""

    # Application
    APP_NAME: str = "Nativo"
    DEBUG: bool = False

    # Security — must be provided. Generate with: openssl rand -hex 32
    SECRET_KEY: str
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 30

    # Database — must be a Postgres URL. Alembic migrations use Postgres-only
    # syntax and will fail against SQLite.
    DATABASE_URL: str

    # CORS — list of allowed origins. Use ["*"] for fully-open dev only.
    BACKEND_CORS_ORIGINS: list[str] = ["http://localhost:5173"]

    # Where account emails (password reset, verification) link back to.
    FRONTEND_URL: str = "http://localhost:5173"

    # Zero-shot speech → IPA model for /transcribe/audio (needs `--extra asr`).
    PHONEME_MODEL: str = "facebook/wav2vec2-xlsr-53-espeak-cv-ft"

    # AI suggestions on Quick Contribute cards (meaning, part of speech,
    # spelling), made by the local `claude` CLI with a Claude subscription.
    # Create the token with `claude setup-token`. Unset = no suggestions.
    CLAUDE_CODE_OAUTH_TOKEN: str | None = None
    CLAUDE_CLI_PATH: str = "claude"
    AI_SUGGEST_MODEL: str = "haiku"
    AI_SUGGEST_TIMEOUT: int = 60
    # Story generator: whole chapters of prose, so a stronger model and a
    # longer wait than the per-word suggestions.
    AI_STORY_MODEL: str = "sonnet"
    AI_STORY_TIMEOUT: int = 300

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
    )


settings = Settings()
