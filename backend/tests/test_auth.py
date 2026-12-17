import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_health(client: AsyncClient) -> None:
    res = await client.get("/health")
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "ok"
    assert body["database"] == "ok"
    assert isinstance(body["snapshots"], list)


@pytest.mark.asyncio
async def test_register_login_and_me(client: AsyncClient) -> None:
    reg = await client.post(
        "/api/auth/register",
        json={
            "email": "Captain@Example.com",
            "username": "captain_xi",
            "password": "supersecretpassword",
        },
    )
    assert reg.status_code == 201
    data = reg.json()
    assert data["user"]["email"] == "captain@example.com"
    assert data["user"]["username"] == "captain_xi"
    token = data["access_token"]

    me = await client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["username"] == "captain_xi"

    # Login by username
    login_user = await client.post(
        "/api/auth/login",
        json={"identifier": "captain_xi", "password": "supersecretpassword"},
    )
    assert login_user.status_code == 200
    assert "access_token" in login_user.json()

    # Login by email (case-insensitive)
    login_email = await client.post(
        "/api/auth/login",
        json={"identifier": "CAPTAIN@EXAMPLE.COM", "password": "supersecretpassword"},
    )
    assert login_email.status_code == 200


@pytest.mark.asyncio
async def test_duplicate_register_and_bad_login(client: AsyncClient) -> None:
    await client.post(
        "/api/auth/register",
        json={
            "email": "dup@example.com",
            "username": "dup_user",
            "password": "supersecretpassword",
        },
    )
    dup = await client.post(
        "/api/auth/register",
        json={
            "email": "dup@example.com",
            "username": "other_user",
            "password": "supersecretpassword",
        },
    )
    assert dup.status_code == 409

    bad = await client.post(
        "/api/auth/login",
        json={"identifier": "dup_user", "password": "wrongpassword"},
    )
    assert bad.status_code == 401
