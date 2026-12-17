from functools import lru_cache
from urllib.parse import urlsplit, urlunsplit

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def normalize_database_url(url: str | None, driver: str = "asyncpg") -> str:
    """Validate DATABASE_URL is present and normalize its SQLAlchemy driver scheme."""
    if url is None or not url.strip():
        raise ValueError("DATABASE_URL is not set")

    cleaned = url.strip()
    if cleaned.startswith("sqlite"):
        return cleaned

    target_scheme = f"postgresql+{driver}"
    for prefix in (
        "postgres://",
        "postgresql://",
        "postgresql+asyncpg://",
        "postgresql+psycopg://",
        "postgresql+psycopg2://",
    ):
        if cleaned.startswith(prefix):
            return f"{target_scheme}://{cleaned[len(prefix):]}"

    return cleaned


def mask_database_url(url: str) -> str:
    """Mask password in a database URL before logging."""
    try:
        parts = urlsplit(url)
        if parts.password is None:
            return url
        netloc = parts.netloc.replace(f":{parts.password}@", ":***@", 1)
        return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
    except Exception:
        return "<masked-database-url>"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    APP_NAME: str = "DraftXI"
    DATABASE_URL: str
    REDIS_URL: str = "redis://localhost:6379/0"

    JWT_SECRET_KEY: str = "dev-secret-key-change-me-in-production"
    JWT_ALGORITHM: str = "HS256"
    JWT_ACCESS_TOKEN_EXPIRE_MINUTES: int = 1440

    CORS_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173,https://draft-11.vercel.app"

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def _validate_and_normalize_db_url(cls, value: str | None) -> str:
        return normalize_database_url(value, driver="asyncpg")

    @property
    def cors_origins_list(self) -> list[str]:
        return [
            cleaned
            for origin in self.CORS_ORIGINS.split(",")
            if (cleaned := origin.strip().rstrip("/"))
        ]


@lru_cache
def get_settings() -> Settings:
    try:
        return Settings()  # type: ignore[call-arg]
    except Exception as exc:
        if "DATABASE_URL" in str(exc):
            raise RuntimeError("DATABASE_URL is not set") from exc
        raise
