import time

import discord
from discord import app_commands
from sqlalchemy.exc import SQLAlchemyError

from .dashboard import incident_card
from .operations import events, reports, states, topics


def staff(bot, i):
    return i.user.guild_permissions.manage_guild or any(
        role.id == bot.staff_role for role in i.user.roles
    )


async def allowed(bot, i, restricted=False):
    channel = bot.get_channel(bot.channel_id)
    if (
        i.guild_id != bot.guild.id
        or not channel
        or not channel.permissions_for(i.user).view_channel
        or (restricted and not staff(bot, i))
    ):
        await i.response.send_message("Access denied.", ephemeral=True)
        return False
    now = time.monotonic()
    if bot.cooldowns.get(i.user.id, 0) > now:
        await i.response.send_message("Please wait a few seconds.", ephemeral=True)
        return False
    bot.cooldowns[i.user.id] = now + 4
    await i.response.defer(ephemeral=True)
    return True


async def execute(
    bot, i, action, number=None, value="", service=None, topic=None, page=1
):
    if not await allowed(bot, i, action not in ("report", "stats")):
        return
    store = bot.store
    actor = str(i.user.id)
    try:
        if action == "stats":
            stats = await store.stats(bot.services)
            card = discord.Embed(
                title="Incident statistics",
                color=0x5865F2,
                description=f"**{stats['active']}** open  ·  **{stats['resolved']}** resolved  ·  **{stats['total']}** total",
            )
            card.add_field(
                name="Mean resolution time",
                value=f"{stats['mean_resolution_seconds'] / 60:.1f} min"
                if stats["resolved"]
                else "No resolutions yet",
            )
            return await i.followup.send(embed=card, ephemeral=True)
        if action in ("report", "create"):
            if service not in bot.services or topic not in topics:
                raise ValueError("Select a configured service and category.")
            if action == "report" and not value.strip():
                raise ValueError("Enter a description.")
            number = await store.submit(
                service,
                topic,
                actor,
                "report" if action == "report" else "manual",
                value,
            )
            if action == "report":
                return await i.followup.send(
                    f"Thank you. Report attached to incident #{number}.", ephemeral=True
                )
        else:
            if not await store.history(bot.services, number):
                raise ValueError("Unknown incident.")
            if action in ("reports", "timeline"):
                rows = await store.notes(
                    number, reports if action == "reports" else events, (page - 1) * 5
                )
                card = discord.Embed(
                    title=f"#{number} · {action.title()} · Page {page}", color=0x5865F2
                )
                for row in rows:
                    text = (
                        row.body
                        if action == "reports"
                        else f"{row.action} {row.note or ''}"
                    )
                    card.add_field(
                        name=f"{row.author if action == 'reports' else row.actor} · <t:{row.created}:R>",
                        value=discord.utils.escape_markdown(text)[:1000],
                        inline=False,
                    )
                if not rows:
                    card.description = "No entries."
                return await i.followup.send(embed=card, ephemeral=True)
            await store.change(number, action, actor, value)
        rows = await store.history(bot.services, number)
        await i.followup.send(
            embed=incident_card(rows), view=Manage(bot, number), ephemeral=True
        )
    except ValueError as exc:
        await i.followup.send(str(exc), ephemeral=True)
    except SQLAlchemyError:
        await i.followup.send("Database temporarily unavailable.", ephemeral=True)


class Manage(discord.ui.View):
    def __init__(self, bot, number):
        super().__init__(timeout=300)
        self.bot = bot
        self.number = number

    @discord.ui.button(label="Assign me", style=discord.ButtonStyle.primary)
    async def assign(self, i, button):
        await execute(self.bot, i, "assign", self.number, str(i.user.id))

    @discord.ui.button(label="Escalate", style=discord.ButtonStyle.danger)
    async def escalate(self, i, button):
        await execute(self.bot, i, "escalate", self.number)

    @discord.ui.button(label="Reports")
    async def show(self, i, button):
        await execute(self.bot, i, "reports", self.number)

    @discord.ui.button(label="Resolve", style=discord.ButtonStyle.success)
    async def resolve(self, i, button):
        await execute(self.bot, i, "resolve", self.number)

    @discord.ui.select(
        placeholder="Change incident status",
        options=[discord.SelectOption(label=s) for s in states],
    )
    async def update(self, i, select):
        await execute(self.bot, i, "update", self.number, select.values[0])


def register(bot, group):
    services = [app_commands.Choice(name=n, value=n) for n in bot.services]
    categories = [app_commands.Choice(name=n, value=n) for n in topics]

    @bot.tree.command(
        name="report", guild=bot.guild, description="Send a private report to staff"
    )
    @app_commands.choices(service=services, topic=categories)
    async def report(
        i: discord.Interaction,
        service: str,
        topic: str,
        description: app_commands.Range[str, 1, 500],
    ):
        await execute(bot, i, "report", value=description, service=service, topic=topic)

    @bot.tree.command(
        name="stats", guild=bot.guild, description="View incident statistics"
    )
    async def stats(i: discord.Interaction):
        await execute(bot, i, "stats")

    @group.command(name="create", description="Staff · Open an incident")
    @app_commands.choices(service=services, topic=categories)
    async def create(i: discord.Interaction, service: str, topic: str):
        await execute(bot, i, "create", service=service, topic=topic)

    @group.command(name="assign", description="Staff · Assign a team member")
    async def assign(i: discord.Interaction, number: int, member: discord.Member):
        await execute(bot, i, "assign", number, str(member.id))

    @group.command(name="update", description="Staff · Post a new status")
    @app_commands.choices(state=[app_commands.Choice(name=s, value=s) for s in states])
    async def update(i: discord.Interaction, number: int, state: str):
        await execute(bot, i, "update", number, state)

    @group.command(name="escalate", description="Staff · Raise priority")
    async def escalate(i: discord.Interaction, number: int):
        await execute(bot, i, "escalate", number)

    @group.command(name="resolve", description="Staff · Close an incident")
    async def resolve(i: discord.Interaction, number: int):
        await execute(bot, i, "resolve", number)

    @group.command(name="reports", description="Staff · Read private reports")
    async def show(
        i: discord.Interaction,
        number: int,
        page: app_commands.Range[int, 1, 1000000] = 1,
    ):
        await execute(bot, i, "reports", number, page=page)

    @group.command(name="timeline", description="Staff · Review changes")
    async def timeline(
        i: discord.Interaction,
        number: int,
        page: app_commands.Range[int, 1, 1000000] = 1,
    ):
        await execute(bot, i, "timeline", number, page=page)
