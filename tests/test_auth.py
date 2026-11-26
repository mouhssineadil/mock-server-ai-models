"""
Tests for API key provisioning and per-provider key enforcement.
"""
import json

import httpx


# ---------------------------------------------------------------------------
# Provisioning
# ---------------------------------------------------------------------------

async def test_create_user_returns_a_key_for_each_provider(client: httpx.AsyncClient):
    response = await client.post("/auth/users", json={"name": "adil"})

    assert response.status_code == 201
    body = response.json()
    assert body["name"] == "adil"
    assert body["user_id"].startswith("usr_")
    assert body["keys"]["lingopal"].startswith("lp_")
    assert body["keys"]["cambai"].startswith("cb_")


async def test_each_user_gets_distinct_keys(client: httpx.AsyncClient):
    first = (await client.post("/auth/users", json={"name": "one"})).json()
    second = (await client.post("/auth/users", json={"name": "two"})).json()

    assert first["user_id"] != second["user_id"]
    assert first["keys"]["lingopal"] != second["keys"]["lingopal"]
    assert first["keys"]["cambai"] != second["keys"]["cambai"]


async def test_created_user_is_persisted_to_disk(client: httpx.AsyncClient, keys_file):
    created = (await client.post("/auth/users", json={"name": "adil"})).json()

    stored = json.loads(keys_file.read_text())
    assert [u["user_id"] for u in stored["users"]] == [created["user_id"]]
    assert stored["users"][0]["keys"] == created["keys"]


async def test_duplicate_name_is_rejected(client: httpx.AsyncClient):
    await client.post("/auth/users", json={"name": "adil"})

    response = await client.post("/auth/users", json={"name": "adil"})

    assert response.status_code == 409


async def test_blank_name_is_rejected(client: httpx.AsyncClient):
    response = await client.post("/auth/users", json={"name": "   "})

    assert response.status_code == 422


# ---------------------------------------------------------------------------
# Retrieval and revocation
# ---------------------------------------------------------------------------

async def test_listing_users_returns_everyone_with_their_keys(client: httpx.AsyncClient):
    created = [
        (await client.post("/auth/users", json={"name": name})).json()
        for name in ("one", "two")
    ]

    response = await client.get("/auth/users")

    assert response.status_code == 200
    assert response.json() == created


async def test_get_user_by_id_returns_its_keys(client: httpx.AsyncClient):
    created = (await client.post("/auth/users", json={"name": "adil"})).json()

    response = await client.get(f"/auth/users/{created['user_id']}")

    assert response.status_code == 200
    assert response.json() == created


async def test_get_unknown_user_returns_404(client: httpx.AsyncClient):
    response = await client.get("/auth/users/usr_missing")

    assert response.status_code == 404
    assert response.json()["detail"] == "User 'usr_missing' not found"


async def test_deleting_a_user_removes_it_from_the_store(
    client: httpx.AsyncClient, keys_file
):
    created = (await client.post("/auth/users", json={"name": "adil"})).json()

    response = await client.delete(f"/auth/users/{created['user_id']}")

    assert response.status_code == 204
    assert (await client.get(f"/auth/users/{created['user_id']}")).status_code == 404
    assert json.loads(keys_file.read_text())["users"] == []


async def test_delete_unknown_user_returns_404(client: httpx.AsyncClient):
    response = await client.delete("/auth/users/usr_missing")

    assert response.status_code == 404
    assert response.json()["detail"] == "User 'usr_missing' not found"


# ---------------------------------------------------------------------------
# Enforcement — Lingopal (/v1/*)
#
# Lingopal is a FastAPI service with an APIKeyHeader scheme, so a missing
# header yields 403 "Not authenticated" and a rejected key yields 401.
# ---------------------------------------------------------------------------

LINGOPAL_ENDPOINT = "/v1/videos/"
CAMBAI_ENDPOINT = "/apis/dub/unknown_task"


async def test_lingopal_accepts_its_own_key(client: httpx.AsyncClient, keys):
    response = await client.get(
        LINGOPAL_ENDPOINT, headers={"X-API-Key": keys["lingopal"]}
    )

    assert response.status_code == 200


async def test_lingopal_rejects_missing_key(client: httpx.AsyncClient):
    response = await client.get(LINGOPAL_ENDPOINT)

    assert response.status_code == 403
    assert response.json() == {"detail": "Not authenticated"}


async def test_lingopal_rejects_unknown_key(client: httpx.AsyncClient):
    response = await client.get(LINGOPAL_ENDPOINT, headers={"X-API-Key": "lp_nope"})

    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid API key"}


async def test_lingopal_rejects_a_cambai_key(client: httpx.AsyncClient, keys):
    """A key is only valid for the provider that issued it."""
    response = await client.get(
        LINGOPAL_ENDPOINT, headers={"X-API-Key": keys["cambai"]}
    )

    assert response.status_code == 401
    assert response.json() == {"detail": "Invalid API key"}


async def test_lingopal_rejects_a_revoked_key(client: httpx.AsyncClient):
    created = (await client.post("/auth/users", json={"name": "adil"})).json()
    await client.delete(f"/auth/users/{created['user_id']}")

    response = await client.get(
        LINGOPAL_ENDPOINT, headers={"X-API-Key": created["keys"]["lingopal"]}
    )

    assert response.status_code == 401


# ---------------------------------------------------------------------------
# Enforcement — Camb.AI (/apis/*)
#
# data/cambai.txt: "For all requests error is just 422", with a detail list.
# ---------------------------------------------------------------------------

async def test_cambai_accepts_its_own_key(client: httpx.AsyncClient, keys):
    """404 from the handler proves the request got past authentication."""
    response = await client.get(
        CAMBAI_ENDPOINT, headers={"x-api-key": keys["cambai"]}
    )

    assert response.status_code == 404
    assert response.json() == {"detail": "Task not found"}


async def test_cambai_rejects_missing_key_with_422(client: httpx.AsyncClient):
    response = await client.get(CAMBAI_ENDPOINT)

    assert response.status_code == 422
    assert response.json()["detail"] == [
        {
            "loc": ["header", "x-api-key"],
            "msg": "field required",
            "type": "value_error.missing",
        }
    ]


async def test_cambai_rejects_unknown_key_with_422(client: httpx.AsyncClient):
    response = await client.get(CAMBAI_ENDPOINT, headers={"x-api-key": "cb_nope"})

    assert response.status_code == 422
    assert response.json()["detail"] == [
        {
            "loc": ["header", "x-api-key"],
            "msg": "invalid api key",
            "type": "value_error.invalid",
        }
    ]


async def test_cambai_rejects_a_lingopal_key(client: httpx.AsyncClient, keys):
    response = await client.get(
        CAMBAI_ENDPOINT, headers={"x-api-key": keys["lingopal"]}
    )

    assert response.status_code == 422


# ---------------------------------------------------------------------------
# Open endpoints and the kill switch
# ---------------------------------------------------------------------------

async def test_operational_endpoints_need_no_key(client: httpx.AsyncClient):
    """The compose healthcheck curls /health without a key; /docs must work too."""
    for path in ("/health", "/admin/jobs", "/openapi.json", "/docs"):
        assert (await client.get(path)).status_code == 200, path


async def test_disabling_auth_lets_unauthenticated_requests_through(
    client: httpx.AsyncClient, monkeypatch
):
    import auth

    monkeypatch.setattr(auth.settings, "auth_enabled", False)

    assert (await client.get(LINGOPAL_ENDPOINT)).status_code == 200
    assert (await client.get(CAMBAI_ENDPOINT)).status_code == 404


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------

async def test_keys_still_validate_after_a_store_reload(
    client: httpx.AsyncClient, keys_file
):
    """A restart must not invalidate previously issued keys."""
    import auth

    created = (await client.post("/auth/users", json={"name": "adil"})).json()

    reloaded = auth.ApiKeyStore(keys_file)
    owner = await reloaded.resolve(created["keys"]["lingopal"], auth.Provider.LINGOPAL)

    assert owner is not None
    assert owner.user_id == created["user_id"]
    assert await reloaded.resolve(
        created["keys"]["lingopal"], auth.Provider.CAMBAI
    ) is None


# ---------------------------------------------------------------------------
# Startup bootstrap
# ---------------------------------------------------------------------------

async def test_bootstrap_issues_a_default_user_when_the_store_is_empty(
    keys_file, monkeypatch
):
    """A fresh server must be usable without provisioning a user by hand."""
    import auth

    monkeypatch.setattr(auth, "key_store", auth.ApiKeyStore(keys_file))
    monkeypatch.setattr(auth.settings, "bootstrap_user_name", "default")

    user = await auth.bootstrap_default_user()

    assert user is not None
    assert user.name == "default"
    assert set(user.keys) == {"lingopal", "cambai", "azure"}


async def test_bootstrap_is_a_no_op_when_users_already_exist(
    client: httpx.AsyncClient,
):
    """Restarting the server must not keep appending users."""
    import auth

    await client.post("/auth/users", json={"name": "adil"})

    assert await auth.bootstrap_default_user() is None
    assert len(await auth.key_store.list_users()) == 1
