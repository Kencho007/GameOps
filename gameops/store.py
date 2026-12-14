from sqlalchemy import Column, Integer, MetaData, String, Table, insert, select, update
from sqlalchemy.ext.asyncio import create_async_engine

schema = MetaData()
services = Table(
    "services",
    schema,
    Column("name", String, primary_key=True),
    Column("streak", Integer),
    Column("checked", Integer),
    Column("active", Integer),
)
incidents = Table(
    "incidents",
    schema,
    Column("id", Integer, primary_key=True),
    Column("name", String),
    Column("opened", Integer),
    Column("closed", Integer),
)
panels = Table(
    "panels",
    schema,
    Column("channel", String, primary_key=True),
    Column("message", String),
)


details = Table(
    "details",
    schema,
    Column("id", Integer, primary_key=True),
    Column("topic", String),
    Column("priority", Integer),
    Column("owner", String),
    Column("state", String),
    Column("source", String),
    Column("key", String, unique=True),
)
events = Table(
    "events",
    schema,
    Column("id", Integer, primary_key=True),
    Column("incident", Integer, index=True),
    Column("actor", String),
    Column("action", String),
    Column("created", Integer),
    Column("note", String),
)
reports = Table(
    "reports",
    schema,
    Column("id", Integer, primary_key=True),
    Column("incident", Integer, index=True),
    Column("author", String),
    Column("body", String),
    Column("created", Integer),
    Column("ticket", String, unique=True),
)


class Store:
    def __init__(self, url="sqlite+aiosqlite:///gameops.db"):
        self.engine = create_async_engine(url)

    async def init(self):
        async with self.engine.begin() as db:
            await db.run_sync(schema.create_all)

    async def record(self, results, now):
        async with self.engine.begin() as db:
            for name, ok in results.items():
                match = services.c.name == name
                old = (await db.execute(select(services).where(match))).first()
                count = old.streak if old else 0
                active = old.active if old else None
                count = min(2, max(0, count) + 1) if ok else max(-3, min(0, count) - 1)
                if count == -3 and not active:
                    active = await db.scalar(
                        select(incidents.c.id)
                        .join(details, details.c.id == incidents.c.id)
                        .where(
                            incidents.c.name == name,
                            incidents.c.closed.is_(None),
                            details.c.source == "report",
                            details.c.topic == "Connectivity",
                        )
                        .order_by(incidents.c.id.desc())
                    )
                    if active:
                        await db.execute(
                            update(details)
                            .where(details.c.id == active)
                            .values(source="monitor", state="Investigating", priority=2)
                        )
                    else:
                        row = await db.execute(
                            insert(incidents).values(name=name, opened=now)
                        )
                        active = row.inserted_primary_key[0]
                    await db.execute(
                        insert(events).values(
                            incident=active,
                            actor="monitor",
                            created=now,
                            action="outage",
                        )
                    )
                elif count == 2 and active:
                    await db.execute(
                        update(incidents)
                        .where(incidents.c.id == active)
                        .values(closed=now)
                    )
                    await db.execute(
                        insert(events).values(
                            incident=active,
                            actor="monitor",
                            created=now,
                            action="resolve",
                        )
                    )
                    active = None
                stmt = (
                    update(services).where(match)
                    if old
                    else insert(services).values(name=name)
                )
                await db.execute(stmt.values(streak=count, checked=now, active=active))

    async def snapshot(self, names):
        async with self.engine.connect() as db:
            rows = (
                await db.execute(select(services).where(services.c.name.in_(names)))
            ).all()
            return {r.name: r for r in rows}

    async def panel(self, channel, message=None):
        match = panels.c.channel == str(channel)
        async with self.engine.begin() as db:
            current = await db.scalar(select(panels.c.message).where(match))
            if message:
                stmt = (
                    update(panels).where(match)
                    if current
                    else insert(panels).values(channel=str(channel))
                )
                await db.execute(stmt.values(message=str(message)))
            return int(current) if current else None
