import pytest
from httpx import AsyncClient


async def _register(client: AsyncClient, username: str) -> tuple[str, str]:
    res = await client.post(
        "/api/auth/register",
        json={
            "email": f"{username}@example.com",
            "username": username,
            "password": "supersecretpassword",
        },
    )
    assert res.status_code == 201
    body = res.json()
    return body["access_token"], body["user"]["id"]


@pytest.mark.asyncio
async def test_create_join_rules_and_kick(client: AsyncClient) -> None:
    comm_token, comm_id = await _register(client, "commish")
    player_token, player_id = await _register(client, "challenger")

    # Create league
    create_res = await client.post(
        "/api/leagues",
        headers={"Authorization": f"Bearer {comm_token}"},
        json={
            "name": "Premier Draft",
            "team_name": "Metro Strikers",
            "format": "T20",
            "max_teams": 4,
        },
    )
    assert create_res.status_code == 201
    league = create_res.json()
    league_id = league["id"]
    invite_code = league["invite_code"]
    assert league["commissioner_id"] == comm_id
    assert league["team_count"] == 1
    assert league["rules"]["squad_size"] == 15

    # Join league
    join_res = await client.post(
        "/api/leagues/join",
        headers={"Authorization": f"Bearer {player_token}"},
        json={"invite_code": invite_code, "team_name": "Harbour XI"},
    )
    assert join_res.status_code == 200
    joined = join_res.json()
    assert joined["team_count"] == 2
    player_team_id = next(t["id"] for t in joined["teams"] if t["user_id"] == player_id)

    # Non-commissioner cannot edit rules
    forbidden = await client.patch(
        f"/api/leagues/{league_id}/rules",
        headers={"Authorization": f"Bearer {player_token}"},
        json={"max_teams": 6},
    )
    assert forbidden.status_code == 403

    # Commissioner can edit rules
    patched = await client.patch(
        f"/api/leagues/{league_id}/rules",
        headers={"Authorization": f"Bearer {comm_token}"},
        json={"max_teams": 6},
    )
    assert patched.status_code == 200
    assert patched.json()["max_teams"] == 6

    # Commissioner can kick player, and kicked player cannot rejoin
    kicked = await client.post(
        f"/api/leagues/{league_id}/kick/{player_team_id}",
        headers={"Authorization": f"Bearer {comm_token}"},
    )
    assert kicked.status_code == 200
    assert kicked.json()["team_count"] == 1

    rejoin = await client.post(
        "/api/leagues/join",
        headers={"Authorization": f"Bearer {player_token}"},
        json={"invite_code": invite_code, "team_name": "Harbour XI"},
    )
    assert rejoin.status_code == 403
