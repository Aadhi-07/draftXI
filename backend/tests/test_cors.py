import pytest
from httpx import AsyncClient

from app.core.config import Settings


def test_cors_origins_parsing_strips_whitespace_and_trailing_slashes() -> None:
    s = Settings(
        DATABASE_URL="sqlite+aiosqlite:///:memory:",
        CORS_ORIGINS=" https://draft-11.vercel.app/ , , http://localhost:5173/ , ",
    )
    assert s.cors_origins_list == [
        "https://draft-11.vercel.app",
        "http://localhost:5173",
    ]


@pytest.mark.asyncio
async def test_cors_preflight_allowed_and_blocked_origins(client: AsyncClient) -> None:
    headers_base = {
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type,authorization",
    }

    # (a) Production Vercel origin
    res_prod = await client.options(
        "/api/auth/register",
        headers={**headers_base, "Origin": "https://draft-11.vercel.app"},
    )
    assert res_prod.status_code == 200
    assert res_prod.headers.get("access-control-allow-origin") == "https://draft-11.vercel.app"

    # (b) Vercel preview origin matching regex
    preview_origin = "https://draft-11-abc123-aadhithiyas-projects.vercel.app"
    res_preview = await client.options(
        "/api/auth/register",
        headers={**headers_base, "Origin": preview_origin},
    )
    assert res_preview.status_code == 200
    assert res_preview.headers.get("access-control-allow-origin") == preview_origin

    # (c) Random disallowed origin must not get Access-Control-Allow-Origin
    res_evil = await client.options(
        "/api/auth/register",
        headers={**headers_base, "Origin": "https://random-origin.example.com"},
    )
    assert "access-control-allow-origin" not in res_evil.headers


@pytest.mark.asyncio
async def test_unhandled_500_returns_json_with_cors_headers() -> None:
    from httpx import ASGITransport
    from app.main import app

    @app.get("/_test_boom")
    async def _boom() -> None:
        raise RuntimeError("boom")

    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        res = await ac.get(
            "/_test_boom",
            headers={"Origin": "https://draft-11.vercel.app"},
        )
    assert res.status_code == 500
    assert res.headers.get("access-control-allow-origin") == "https://draft-11.vercel.app"
    assert "RuntimeError: boom" in res.json()["detail"]
