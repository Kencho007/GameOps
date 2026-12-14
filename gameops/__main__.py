import asyncio
import json
import logging
import os
import time

import aiohttp
import discord
from aiohttp import web
from discord import app_commands
from discord.ext import tasks
from dotenv import load_dotenv
from sqlalchemy.exc import SQLAlchemyError

from .actions import Manage, allowed, register, staff
from .api import create_api
from .checks import parse_services, probe
from .dashboard import Browse, Controls, dashboard, incident_card
from .operations import Operations

log = logging.getLogger("gameops")


class Bot(discord.Client):
    def __init__(self, guild, channel, services):
        super().__init__(
            intents=discord.Intents(guilds=True),
            allowed_mentions=discord.AllowedMentions.none(),
        )
        self.guild = discord.Object(id=guild)
        self.channel_id = channel
        self.services = services
        self.store = Operations()
        self.staff_role = int(os.getenv("STAFF_ROLE_ID") or 0)
        self.alerts = int(os.getenv("ALERT_CHANNEL_ID") or 0)
        self.runner = None
        self.cooldowns = {}
        self.tree = app_commands.CommandTree(self)
        self.tree.command(
            name="status", description="Check service availability", guild=self.guild
        )(self.status)
        group = app_commands.Group(name="incident", description="Browse incidents")
        group.command(name="list", description="Show active and recent incidents")(
            self.history
        )
        group.command(name="view", description="Look up an incident by number")(
            self.detail
        )
        register(self, group)
        self.tree.add_command(group, guild=self.guild)

    async def setup_hook(self):
        await self.store.init()
        self.add_view(Controls(self))
        await self.tree.sync(guild=self.guild)
        if secret := os.getenv("API_TOKEN"):
            self.runner = web.AppRunner(
                create_api(self.store, self.services, secret), access_log=None
            )
            await self.runner.setup()
            await web.TCPSite(
                self.runner,
                os.getenv("API_HOST", "127.0.0.1"),
                int(os.getenv("API_PORT", "8080")),
            ).start()
        self.monitor.start()

    async def close(self):
        if self.runner:
            await self.runner.cleanup()
        job = self.monitor.get_task()
        if job:
            job.cancel()
            await asyncio.gather(job, return_exceptions=True)
        await self.store.engine.dispose()
        await super().close()

    async def status(self, interaction: discord.Interaction):
        await self.reply(interaction)

    async def history(
        self,
        interaction: discord.Interaction,
        page: app_commands.Range[int, 1, 1000000] = 1,
    ):
        await self.reply(interaction, True, page=page)

    async def detail(self, interaction: discord.Interaction, number: int):
        await self.reply(interaction, True, number)

    async def reply(self, i, history=False, number=None, page=1):
        if not await allowed(self, i):
            return
        try:
            view = discord.utils.MISSING
            if history:
                rows = await self.store.history(self.services, number, (page - 1) * 12)
                card = incident_card(rows)
                if rows and number is None:
                    view = Browse(self, rows)
                elif number and rows and staff(self, i):
                    view = Manage(self, number)
            else:
                card = await self.card()
        except SQLAlchemyError as exc:
            log.error("query_failed %s", type(exc).__name__)
            return await i.followup.send(
                "Status temporarily unavailable.", ephemeral=True
            )
        await i.followup.send(embed=card, ephemeral=True, view=view)

    async def card(self):
        rows = await self.store.snapshot(self.services)
        active = await self.store.history(self.services, active=True)
        stats = await self.store.stats(self.services)
        return dashboard(self.services, rows, active, stats["active"])

    async def publish(self):
        channel = self.get_channel(self.channel_id)
        if (
            not isinstance(channel, discord.TextChannel)
            or channel.guild.id != self.guild.id
        ):
            raise ValueError("Invalid status channel")
        card = await self.card()
        message = await self.store.panel(channel.id)
        if message:
            try:
                await channel.get_partial_message(message).edit(
                    embed=card, view=Controls(self)
                )
                return
            except discord.NotFound:
                pass
        sent = await channel.send(embed=card, view=Controls(self))
        await self.store.panel(channel.id, sent.id)

    async def announce(self):
        channel = self.get_channel(self.alerts)
        if (
            not isinstance(channel, discord.TextChannel)
            or channel.guild.id != self.guild.id
        ):
            raise ValueError("Invalid alert channel")
        key = f"alerts-{self.alerts}"
        pending = await self.store.pending(
            self.services, await self.store.panel(key) or 0
        )
        if not pending:
            return
        lines = []
        for event in pending:
            marker = {"outage": "🔴", "resolve": "🟢", "escalate": "🟠"}.get(
                event.action, "🔵"
            )
            label = event.note if event.action == "update" else event.action.title()
            lines.append(
                f"{marker} **#{event.incident} · {event.name}** — {label} · <t:{event.created}:R>"
            )
        await channel.send(
            embed=discord.Embed(
                title="Incident updates", description="\n".join(lines), color=0x5865F2
            )
        )
        await self.store.panel(key, pending[-1].id)

    @tasks.loop(seconds=30)
    async def monitor(self):
        await self.wait_until_ready()
        self.cooldowns = {
            k: v for k, v in self.cooldowns.items() if v > time.monotonic()
        }
        try:
            async with aiohttp.ClientSession(
                cookie_jar=aiohttp.DummyCookieJar()
            ) as session:
                results = await asyncio.gather(
                    *(probe(session, url) for url in self.services.values())
                )
            await self.store.record(dict(zip(self.services, results)), int(time.time()))
            await self.publish()
            if self.alerts:
                await self.announce()
        except (
            SQLAlchemyError,
            discord.HTTPException,
            OSError,
            ValueError,
            aiohttp.ClientError,
        ) as exc:
            log.error("monitor_failed %s", type(exc).__name__)


class JsonLog(logging.Formatter):
    def format(self, record):
        return json.dumps(
            {
                "time": self.formatTime(record),
                "level": record.levelname,
                "logger": record.name,
                "message": record.getMessage(),
            }
        )


if __name__ == "__main__":
    load_dotenv()
    handler = logging.StreamHandler()
    handler.setFormatter(JsonLog())
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    try:
        token = os.environ["DISCORD_TOKEN"].strip()
        if not token:
            raise ValueError
        bot = Bot(
            int(os.environ["GUILD_ID"]),
            int(os.environ["STATUS_CHANNEL_ID"]),
            parse_services(os.environ["SERVICES"]),
        )
    except (KeyError, TypeError, ValueError):
        raise SystemExit("Missing or invalid settings. See .env.example.") from None
    bot.run(token, log_handler=None)
