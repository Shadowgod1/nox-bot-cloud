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


# ---- what the bots report (provisioner -> /internal/stats) ----------------------------------

STATS = {"reachable": True, "wa_status": "open", "wa_phone": "77012345678", "wa_linked_at": "2026-12-01T09:00:00+00:00",
         "wa_last_seen_at": "2026-12-03T12:00:00+00:00", "conversations": 12, "conversations_30d": 9, "needs_operator": 1,
         "msgs_in_30d": 140, "msgs_bot_30d": 120, "msgs_operator_30d": 6, "bookings_30d": 4,
         "bookings_confirmed_30d": 3, "last_inbound_at": "2026-12-03T11:00:00+00:00", "inbound_failed_24h": 0}


async def test_internal_stats_upsert_and_overview(client, pool, internal):
    from tests.conftest import staff_login

    await make_account(pool, slug="salon", email="a@example.kz", local=False)
    await make_account(pool, slug="klinika", email="b@example.kz", local=False)
    await make_account(pool, slug="lokal", email="c@example.kz", local=True)
    r = await internal.post("/internal/stats", json={"bots": [
        {"slug": "salon", **STATS},
        {"slug": "klinika", "reachable": True, "wa_status": "close", "wa_error": "evolution unreachable: ConnectError"},
        {"slug": "lokal", **STATS},  # a local install is not on this host: ignored
        {"slug": "chuzhoi", **STATS},  # no such account: ignored
    ]})
    assert r.status_code == 200, r.text
    assert await pool.fetchval("SELECT count(*) FROM bot_stats") == 2
    # the next upload overwrites
    assert (await internal.post("/internal/stats", json={"bots": [{"slug": "salon", **STATS, "msgs_in_30d": 150}]})
            ).status_code == 200
    await staff_login(client, pool)
    body = (await client.get("/api/staff/bots")).json()
    rows = {b["slug"]: b for b in body["bots"]}
    salon = rows["salon"]["stats"]
    assert salon["wa_status"] == "open" and salon["wa_phone"] == "77012345678" and salon["msgs_in_30d"] == 150
    assert salon["collected_at"] and rows["klinika"]["stats"]["wa_status"] == "close"
    assert rows["lokal"]["stats"] is None
    t = body["totals"]
    assert t["wa_connected"] == 1 and t["msgs_in_30d"] == 150 and t["bookings_30d"] == 4 and t["needs_operator"] == 1
    aid = rows["salon"]["id"]
    assert (await client.get(f"/api/staff/applications/{aid}")).json()["stats"]["conversations"] == 12


async def test_internal_stats_rejects_bad_values_and_needs_the_token(internal, pool):
    await make_account(pool, slug="salon", local=False)
    bad = await internal.post("/internal/stats", json={"bots": [{"slug": "salon", "reachable": True, "msgs_in_30d": -1}]})
    assert bad.status_code == 422
    bad = await internal.post("/internal/stats", json={"bots": [{"slug": "salon", "reachable": True, "wa_phone": "+7 701"}]})
    assert bad.status_code == 422
    internal.headers["X-Nox-Provisioner-Token"] = "wrong"
    assert (await internal.post("/internal/stats", json={"bots": []})).status_code == 401
    assert await pool.fetchval("SELECT count(*) FROM bot_stats") == 0


async def test_daily_coins_and_funnel(client, pool, internal, other):
    from tests.conftest import staff_login

    a, _ = await make_account(pool, slug="salon", local=False, email="salon@example.kz")
    await spend(pool, a, 10, "d0")
    await spend(pool, a, 5, "d0b")
    await spend(pool, a, 7, "d3", days_ago=3)
    await spend(pool, a, 99, "old", days_ago=45)
    # funnel: salon got a bot (done create job), linked WhatsApp and paid; a new application only verified
    await pool.execute("INSERT INTO jobs(account_id, kind, slug, status) VALUES ($1, 'create', 'salon', 'done')", a)
    await pool.execute("INSERT INTO payments(account_id, amount_kzt) VALUES ($1, 59990)", a)
    await internal.post("/internal/stats", json={"bots": [{"slug": "salon", **STATS}]})
    await register_verified(other)
    await make_account(pool, slug="udalen", email="gone@example.kz", local=False, status="removed")  # not counted
    await staff_login(client, pool)
    body = (await client.get("/api/staff/bots")).json()
    daily = body["daily"]
    assert len(daily) == 30 and daily[-1]["coins"] == 15 and sum(d["coins"] for d in daily) == 22
    assert body["funnel"] == {"registered": 2, "verified": 2, "tariff_chosen": 1, "bot_created": 1,
                              "wa_connected": 1, "paid": 1}
