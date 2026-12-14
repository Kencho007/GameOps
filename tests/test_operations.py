import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp import ClientSession, web
from aiohttp.test_utils import TestClient, TestServer

from gameops.__main__ import Bot
from gameops.actions import execute
from gameops.api import create_api
from gameops.checks import probe
from gameops.operations import Operations, events, reports


@pytest.fixture
async def store(tmp_path):
    db = Operations(f"sqlite+aiosqlite:///{tmp_path.as_posix()}/data.db")
    await db.init()
    yield db
    await db.engine.dispose()


async def test_report_race(store):
    ids = await asyncio.gather(
        *(
            store.submit("RP", "Connectivity", str(i), "report", "private")
            for i in range(12)
        )
    )
    assert len(set(ids)) == 1
    for n in range(3):
        await store.record({"RP": False}, n)
    rows = await store.history(["RP"])
    assert len(rows) == 1 and rows[0].reports == 12 and rows[0].source == "monitor"
    with pytest.raises(ValueError):
        await store.change(ids[0], "resolve", "12")
    assert len(await store.notes(ids[0], reports, 10)) == 2
    assert len(await store.pending(["RP"], 0)) == 2


async def test_lifecycle(store):
    n = await store.submit("RP", "Gameplay", "3")
    for action, value in [("assign", "42"), ("escalate", ""), ("update", "Monitoring")]:
        await store.change(n, action, "3", value)
    row = (await store.history(["RP"]))[0]
    assert (row.owner, row.priority, row.state) == ("42", 1, "Monitoring")
    await store.change(n, "resolve", "3")
    assert len(await store.notes(n, events)) == 5
    assert (await store.stats(["RP"]))["resolved"] == 1
    with pytest.raises(ValueError):
        await store.change(n, "assign", "3", "4")


async def test_api(store):
    token = "a" * 40
    async with TestClient(TestServer(create_api(store, ["RP"], token))) as client:
        assert (await client.get("/stats")).status == 401
        headers = {"Authorization": "Bearer " + token}
        data = {"service": "RP", "status": "down", "id": "123"}

        async def post(path):
            response = await client.post(path, json=data, headers=headers)
            assert response.status == 200
            return (await response.json())["incident"]

        n = await post("/webhook")
        assert n == await post("/webhook")
        data["body"] = "private"
        assert n == await post("/tickets") == await post("/tickets")
        data["status"] = "up"
        assert n == await post("/webhook")
        rows = await (await client.get("/incidents", headers=headers)).json()
        assert (
            len(rows) == 1
            and rows[0]["reports"] == 1
            and rows[0]["state"] == "Resolved"
            and "private" not in str(rows)
        )
        assert (await client.post("/tickets", json={}, headers=headers)).status == 400


async def test_limit(store, monkeypatch):
    from gameops import api

    monkeypatch.setattr(api, "time", MagicMock(monotonic=lambda: 1))
    async with TestClient(TestServer(create_api(store, ["RP"], "x" * 40))) as client:
        for _ in range(120):
            response = await client.get("/stats")
            response.release()
        assert (await client.get("/stats")).status == 429


async def test_privileges(store):
    bot = Bot(1, 2, {"RP": "https://example.org"})
    bot.store = store
    bot.get_channel = lambda _: MagicMock()
    i = MagicMock(guild_id=1, response=AsyncMock(), followup=AsyncMock())
    i.user.guild_permissions.manage_guild = False
    i.user.roles = []
    await execute(bot, i, "create", service="RP", topic="Other")
    assert not await store.history(["RP"])
    i.user.guild_permissions.manage_guild = True
    await execute(bot, i, "create", service="RP", topic="Other")
    assert len(await store.history(["RP"])) == 1
    assert i.followup.send.call_args.kwargs["view"].children
    assert all(
        command.to_dict(bot.tree) for command in bot.tree.get_commands(guild=bot.guild)
    )


async def test_checks():
    async def handler(request):
        return web.json_response({"vars": {}, "online": True})

    app = web.Application()
    app.router.add_get("/", handler)
    async with TestServer(app) as server, ClientSession() as session:
        for kind in ("redm", "fivem", "altv", "ragemp"):
            assert await probe(
                session, {"type": kind, "url": str(server.make_url("/"))}
            )
        assert await probe(
            session, {"type": "tcp", "url": f"tcp://127.0.0.1:{server.port}"}
        )
