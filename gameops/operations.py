import asyncio
import time

from sqlalchemy import func, insert, select, update

from .store import Store, details, events, incidents, reports, services

states = ("Investigating", "Identified", "Monitoring")
topics = ("Connectivity", "Performance", "Gameplay", "Other")


class Operations(Store):
    def __init__(self, *args):
        super().__init__(*args)
        self.lock = asyncio.Lock()

    async def record(self, results, now):
        async with self.lock:
            await super().record(results, now)

    async def submit(
        self,
        name,
        topic,
        actor,
        source="manual",
        body="",
        ticket=None,
        key=None,
        recovered=False,
    ):
        now = int(time.time())
        async with self.lock, self.engine.begin() as db:
            if ticket:
                prior = await db.scalar(
                    select(reports.c.incident).where(reports.c.ticket == ticket)
                )
                if prior:
                    return prior
            number = None
            if key:
                number = await db.scalar(
                    select(details.c.id).where(details.c.key == key)
                )
                if recovered:
                    if number:
                        await self._change(db, number, "resolve", actor, "")
                    return number
                if number:
                    return number
            if source == "report":
                if topic == "Connectivity":
                    number = await db.scalar(
                        select(services.c.active).where(services.c.name == name)
                    )
                if not number:
                    number = await db.scalar(
                        select(incidents.c.id)
                        .join(details, details.c.id == incidents.c.id)
                        .where(
                            incidents.c.name == name,
                            incidents.c.closed.is_(None),
                            details.c.topic == topic,
                        )
                        .order_by(incidents.c.id.desc())
                    )
            if not number:
                result = await db.execute(
                    insert(incidents).values(name=name, opened=now)
                )
                number = result.inserted_primary_key[0]
                await db.execute(
                    insert(details).values(
                        id=number,
                        topic=topic,
                        priority=4 if source == "report" else 2,
                        state="Reported" if source == "report" else "Investigating",
                        source=source,
                        key=key,
                    )
                )
                await db.execute(
                    insert(events).values(
                        incident=number, actor=actor, created=now, action="opened"
                    )
                )
            if source == "report":
                await db.execute(
                    insert(reports).values(
                        incident=number,
                        author=actor,
                        created=now,
                        body=body,
                        ticket=ticket,
                    )
                )
            return number

    async def change(self, number, action, actor, value=""):
        async with self.lock, self.engine.begin() as db:
            await self._change(db, number, action, actor, value)

    async def _change(self, db, number, action, actor, value):
        row = (
            await db.execute(select(incidents).where(incidents.c.id == number))
        ).first()
        if not row or row.closed is not None:
            raise ValueError("Incident is missing or already resolved.")
        match = details.c.id == number
        info = (await db.execute(select(details).where(match))).first()
        now = int(time.time())
        if not info:
            await db.execute(
                insert(details).values(
                    id=number,
                    topic="Connectivity",
                    priority=2,
                    state="Investigating",
                    source="monitor",
                )
            )
        if action == "resolve":
            if not info or info.source == "monitor":
                raise ValueError(
                    "Monitored incidents close after two successful checks."
                )
            await db.execute(
                update(incidents).where(incidents.c.id == number).values(closed=now)
            )
            patch = {"state": "Resolved", "key": None}
        elif action == "assign" and value:
            patch = {"owner": value}
        elif action == "update" and value in states:
            patch = {"state": value}
        elif action == "escalate":
            patch = {"priority": max(1, (info.priority if info else 2) - 1)}
        else:
            raise ValueError("Invalid action.")
        await db.execute(update(details).where(match).values(**patch))
        await db.execute(
            insert(events).values(
                incident=number, actor=actor, created=now, action=action, note=value
            )
        )

    async def history(self, names, number=None, offset=0, active=False):
        i = incidents.c
        d = details.c
        count = (
            select(func.count())
            .select_from(reports)
            .where(reports.c.incident == i.id)
            .scalar_subquery()
        )
        stmt = (
            select(
                incidents,
                d.topic,
                d.priority,
                d.owner,
                d.state,
                d.source,
                count.label("reports"),
            )
            .outerjoin(details, d.id == i.id)
            .where(i.name.in_(names))
        )
        if number is not None:
            stmt = stmt.where(i.id == number)
        if active:
            stmt = stmt.where(i.closed.is_(None))
        async with self.engine.connect() as db:
            return (
                await db.execute(
                    stmt.order_by(i.closed.is_not(None), i.id.desc())
                    .offset(offset)
                    .limit(12)
                )
            ).all()

    async def notes(self, number, table, offset=0):
        async with self.engine.connect() as db:
            return (
                await db.execute(
                    select(table)
                    .where(table.c.incident == number)
                    .order_by(table.c.id.desc())
                    .limit(5)
                    .offset(offset)
                )
            ).all()

    async def stats(self, names):
        i = incidents.c
        async with self.engine.connect() as db:
            total, closed, avg = (
                await db.execute(
                    select(
                        func.count(),
                        func.count(i.closed),
                        func.avg(i.closed - i.opened),
                    ).where(i.name.in_(names))
                )
            ).one()
            return {
                "total": total,
                "active": total - closed,
                "resolved": closed,
                "mean_resolution_seconds": round(avg or 0),
            }

    async def pending(self, names, cursor):
        async with self.engine.connect() as db:
            return (
                await db.execute(
                    select(events, incidents.c.name)
                    .join(incidents, incidents.c.id == events.c.incident)
                    .where(events.c.id > cursor, incidents.c.name.in_(names))
                    .order_by(events.c.id)
                    .limit(10)
                )
            ).all()
