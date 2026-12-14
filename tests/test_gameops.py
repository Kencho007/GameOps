from unittest.mock import AsyncMock, MagicMock

import aiohttp
import discord
import pytest
from aiohttp import web

from gameops.__main__ import Bot, parse_services, probe
from gameops.dashboard import Controls, dashboard, incident_card
from gameops.operations import Operations as Store


async def test_outages(tmp_path):
    url = f"sqlite+aiosqlite:///{tmp_path.as_posix()}/test.db"
    db = Store(url)
    await db.init()
    names = {"Main": False, "Login": False}
    for n in range(2):
        await db.record(names, n)
    assert not await db.history(names)
    await db.record(names, 3)
    initial = await db.history(names)
    assert len(initial) == 2
    await db.engine.dispose()
    db = Store(url)
    await db.init()
    await db.record(names, 4)
    assert initial == await db.history(names)
    names["Login"] = True
    await db.record(names, 5)
    assert initial == await db.history(names)
    await db.record(names, 6)
    rows = await db.history(names)
    assert rows[0].name == "Main" and rows[0].closed is None
    assert rows[1].closed == 6
    assert len(incident_card(rows).fields) == 2
    assert "1/2" in dashboard(names, await db.snapshot(names)).description
    await db.record({"Main": True}, 7)
    await db.record({"Main": True}, 8)
    assert (await db.history(names, rows[0].id))[0].closed == 8
    assert "operational" in dashboard(names, await db.snapshot(names)).title
    await db.engine.dispose()


async def test_http():
    async def handle(req):
        return web.Response(status=int(req.match_info["code"]))

    app = web.Application()
    app.router.add_get("/{code}", handle)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 0).start()
    try:
        async with aiohttp.ClientSession() as session:
            for code in (200, 204, 302, 503):
                assert await probe(
                    session, f"http://127.0.0.1:{runner.addresses[0][1]}/{code}"
                ) == (code < 300)
    finally:
        await runner.cleanup()


async def test_discord():
    bot = Bot(1, 2, {"Game": "http://localhost"})
    bot.store = Store("sqlite+aiosqlite://")
    await bot.store.init()
    channel = MagicMock(spec=discord.TextChannel)
    channel.guild.id = 1
    channel.id = 2
    channel.send.return_value.id = 99
    channel.get_partial_message.return_value.edit = AsyncMock()
    bot.get_channel = lambda _: channel
    await bot.publish()
    await bot.publish()
    channel.send.assert_awaited_once()
    channel.get_partial_message.assert_called_once_with(99)
    channel.get_partial_message.return_value.edit.assert_awaited_once()
    view = Controls(bot)
    assert view.is_persistent()
    i = MagicMock()
    i.guild_id = 1
    i.response = AsyncMock()
    i.followup = AsyncMock()
    channel.permissions_for.return_value.view_channel = False
    await bot.reply(i)
    i.response.defer.assert_not_called()
    channel.permissions_for.return_value.view_channel = True
    await view.children[0].callback(i)
    await bot.reply(i)
    i.followup.send.assert_awaited_once()
    assert i.followup.send.call_args.kwargs["ephemeral"]
    assert "wait" in i.response.send_message.call_args.args[0]
    assert {c.name for c in bot.tree.walk_commands(guild=bot.guild)} >= {
        "incident",
        "status",
        "list",
        "view",
    }
    await bot.store.engine.dispose()


@pytest.mark.parametrize(
    "raw", ["{}", '{"Game":"file:///foo"}', '{"Game":"https://user:pass@host"}']
)
def test_invalid_config(raw):
    with pytest.raises(ValueError):
        parse_services(raw)
