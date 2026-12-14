import discord


def dashboard(names, rows, active=(), total=None):
    down = sum(bool(r.active) for r in rows.values())
    healthy = sum(r.streak > 0 and not r.active for r in rows.values())
    if total and not down:
        title, color = "Open incidents", 0xEAB34B
    elif down:
        title, color = "Service disruption", 0xED555A
    elif healthy < len(names):
        title, color = "Checking services", 0xEAB34B
    else:
        title, color = "All systems operational", 0x23BA86
    card = discord.Embed(
        title=title,
        color=color,
        description=f"**{healthy}/{len(names)}** online　 •　 **{total if total is not None else down}** active incidents",
    )
    card.set_author(name="GAMEOPS   /   LIVE STATUS")
    lines = []
    for name in names:
        row = rows.get(name)
        if not row:
            state = "⚪", "Waiting"
        elif row.active:
            state = (
                "🔴" if row.streak < 0 else "🟠",
                f"{'Offline' if row.streak < 0 else 'Recovering'} · #{row.active}",
            )
        elif row.streak < 0:
            state = "🟡", f"Retrying · {-row.streak}/3"
        else:
            state = "🟢", "Online"
        lines.append(f"{state[0]}  **{name}**  ·  {state[1]}")
    card.add_field(name="Services", value="\n".join(lines), inline=False)
    if active:
        lines = [
            f"**#{r.id}** · {r.name} / {r.topic or 'Connectivity'} · P{r.priority or 2} · {r.state or 'Investigating'}"
            for r in active[:5]
        ]
        card.add_field(
            name="Latest open incidents", value="\n".join(lines), inline=False
        )
    if rows:
        card.add_field(
            name="Last check",
            value=f"<t:{max(r.checked for r in rows.values())}:R>",
            inline=False,
        )
    card.set_footer(text="GameOps  •  Checks every 30s  •  Data stale after 90s")
    return card


def incident_card(rows):
    card = discord.Embed(title="Incident history", color=0x7289DA)
    for row in rows:
        status = (
            f"🟢 Resolved <t:{row.closed}:R>"
            if row.closed
            else f"🔴 {row.state or 'Investigating'}"
        )
        card.add_field(
            name=f"#{row.id}  ·  {row.name} / {row.topic or 'Connectivity'}  ·  P{row.priority or 2}",
            value=f"{status}  •  Started <t:{row.opened}:R>\n{row.reports} reports · {f'<@{row.owner}>' if row.owner else 'Unassigned'}",
            inline=False,
        )
    if not rows:
        card.description = "No matching incidents."
    card.set_footer(text="GameOps  •  Active first  •  Up to 12 results")
    return card


class Controls(discord.ui.View):
    def __init__(self, bot):
        super().__init__(timeout=None)
        self.bot = bot

    @discord.ui.button(
        label="Status",
        emoji="📡",
        style=discord.ButtonStyle.primary,
        custom_id="gameops:status",
    )
    async def status(self, interaction, button):
        await self.bot.reply(interaction)

    @discord.ui.button(label="Incidents", emoji="📋", custom_id="gameops:history")
    async def history(self, interaction, button):
        await self.bot.reply(interaction, True)

    @discord.ui.button(label="Statistics", emoji="📊", custom_id="gameops:stats")
    async def stats(self, interaction, button):
        from .actions import execute

        await execute(self.bot, interaction, "stats")


class Browse(discord.ui.View):
    def __init__(self, bot, rows):
        super().__init__(timeout=300)
        picker = discord.ui.Select(
            placeholder="Open an incident",
            options=[
                discord.SelectOption(
                    label=f"#{r.id} · {r.name}",
                    description=f"{r.topic or 'Connectivity'} · {'Resolved' if r.closed else r.state or 'Investigating'}",
                    value=str(r.id),
                )
                for r in rows
            ],
        )

        async def open_incident(interaction):
            await bot.reply(interaction, True, int(picker.values[0]))

        picker.callback = open_incident
        self.add_item(picker)
