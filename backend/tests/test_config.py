import pytest

from app.core.config import mask_database_url, normalize_database_url


def test_normalize_database_url_schemes() -> None:
    assert (
        normalize_database_url("postgresql://user:pass@host:5432/db", driver="asyncpg")
        == "postgresql+asyncpg://user:pass@host:5432/db"
    )
    assert (
        normalize_database_url("postgres://user:pass@host:5432/db", driver="asyncpg")
        == "postgresql+asyncpg://user:pass@host:5432/db"
    )
    assert (
        normalize_database_url("postgresql+psycopg://user:pass@host:5432/db", driver="asyncpg")
        == "postgresql+asyncpg://user:pass@host:5432/db"
    )
    assert (
        normalize_database_url("postgresql://user:pass@host:5432/db", driver="psycopg")
        == "postgresql+psycopg://user:pass@host:5432/db"
    )


def test_normalize_database_url_missing_raises() -> None:
    with pytest.raises(ValueError, match="DATABASE_URL is not set"):
        normalize_database_url(None)
    with pytest.raises(ValueError, match="DATABASE_URL is not set"):
        normalize_database_url("   ")


def test_mask_database_url() -> None:
    masked = mask_database_url("postgresql+asyncpg://postgres:supersecret@host:5432/railway")
    assert "supersecret" not in masked
    assert "***" in masked
