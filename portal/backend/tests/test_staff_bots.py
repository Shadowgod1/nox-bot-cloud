"""Staff overview of the bots and their coin spend; a view-only staff account for managers."""

from nox_portal.security import hash_password_sync
from tests.conftest import csrf, register_verified
from tests.gw import make_account

PASSWORD = "viewer-password-1"


async def make_viewer(pool, email: str = "managers@example.kz") -> int:
    return await pool.fetchval(
        "INSERT INTO staff(email, name, password_hash, role) VALUES ($1, 'Менеджеры', $2, 'viewer') RETURNING id",
        email, hash_password_sync(PASSWORD))


async def viewer_login(c, pool) -> None:
    await make_viewer(pool)
    r = await c.post("/api/staff/auth/login", json={"email": "managers@example.kz", "password": PASSWORD})
    assert r.status_code == 200, r.text
    assert r.json()["role"] == "viewer"


async def spend(pool, aid: int, coins: float, tag: str, days_ago: int = 0) -> None:
    await pool.execute(
        "INSERT INTO llm_usage(account_id, provider, model, coins, request_id, created_at)"
        " VALUES ($1, 'anthropic', 'claude-haiku-5-5', $2, $3, clock_timestamp() - make_interval(days => $4))",
        aid, coins, tag, days_ago)


async def test_bots_overview_lists_bots_with_spend_and_totals(client, pool):
    from tests.conftest import staff_login

    a, _ = await make_account(pool, coins=1000, slug="salon", email="a@example.kz")
    b, _ = await make_account(pool, coins=60000, slug="klinika", email="b@example.kz", tariff="business")
    await make_account(pool, coins=1000, slug="ushel", email="c@example.kz", status="removed")
    await spend(pool, a, 120.5, "r1")
    await spend(pool, a, 30, "r2")
    await spend(pool, b, 2000, "r3")
    await staff_login(client, pool)
    r = await client.get("/api/staff/bots")
    assert r.status_code == 200, r.text
    body = r.json()
    rows = {row["slug"]: row for row in body["bots"]}
    assert set(rows) == {"salon", "klinika"}  # removed bots are not listed
    salon = rows["salon"]
    assert salon["spent"] == 150.5 and salon["coins_left"] == 849 and salon["monthly_limit"] == 1000
    assert salon["requests_30d"] == 2 and salon["coins_30d"] == 150.5 and salon["last_used_at"]
    assert rows["klinika"]["tariff"] == "business" and rows["klinika"]["spent"] == 2000
    # most spend first
    assert [row["slug"] for row in body["bots"]] == ["klinika", "salon"]
    t = body["totals"]
    assert t["bots"] == 2 and t["active"] == 2 and t["coins_30d"] == 2150.5 and t["usd_30d"] == 2.15


async def test_bots_overview_counts_last_30_days_only(client, pool):
    from tests.conftest import staff_login

    a, _ = await make_account(pool, coins=1000)
    await spend(pool, a, 10, "new", days_ago=1)
    await spend(pool, a, 500, "old", days_ago=40)
    await staff_login(client, pool)
    row = (await client.get("/api/staff/bots")).json()["bots"][0]
    assert row["coins_30d"] == 10 and row["requests_30d"] == 1


async def test_bot_without_usage_and_without_period(client, pool, other):
    from tests.conftest import staff_login

    await register_verified(other)
    await pool.execute("UPDATE accounts SET status = 'failed', slug = 'nov'")
    await staff_login(client, pool)
    row = (await client.get("/api/staff/bots")).json()["bots"][0]
    assert row["status"] == "failed" and row["last_used_at"] is None and row["coins_30d"] == 0
    assert row["coins_left"] is None and row["spent"] is None


async def test_viewer_sees_everything_but_changes_nothing(app, client, pool, other):
    from tests.test_staff import _staff_routes

    await register_verified(other)
    aid = await pool.fetchval("SELECT id FROM accounts")
    await viewer_login(client, pool)
    assert (await client.get("/api/staff/auth/me")).json()["role"] == "viewer"
    assert (await client.get("/api/staff/bots")).status_code == 200
    assert (await client.get("/api/staff/applications")).status_code == 200
    assert (await client.get(f"/api/staff/applications/{aid}")).status_code == 200
    for method, path in _staff_routes(app):
        if method == "POST":
            r = await client.post(path, headers=csrf(client), json={"coins": 30000, "reason": "xxx", "confirm_slug": "x"})
            assert r.status_code == 403, (path, r.status_code)
            assert r.json()["error"]["code"] == "view_only", path
    assert await pool.fetchval("SELECT status FROM accounts WHERE id = $1", aid) == "verified"
    assert await pool.fetchval("SELECT count(*) FROM jobs") == 0


async def test_admin_role_is_the_default(client, pool):
    from tests.conftest import staff_login

    await staff_login(client, pool)
    assert (await client.get("/api/staff/auth/me")).json()["role"] == "admin"
