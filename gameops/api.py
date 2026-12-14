import hmac
import time

from aiohttp import web

from .operations import topics


def create_api(store, names, secret):
    if len(secret) < 32 or not secret.isascii():
        raise ValueError("Use a random ASCII API token of at least 32 characters")
    window = 0
    calls = 0

    @web.middleware
    async def guard(request, handler):
        nonlocal window, calls
        minute = int(time.monotonic() // 60)
        if minute != window:
            window, calls = minute, 0
        calls += 1
        if calls > 120:
            raise web.HTTPTooManyRequests()
        if not hmac.compare_digest(
            request.headers.get("Authorization", "").encode(),
            b"Bearer " + secret.encode(),
        ):
            raise web.HTTPUnauthorized()
        try:
            return await handler(request)
        except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
            raise web.HTTPBadRequest(text="Invalid request") from None

    async def read(request):
        if request.path == "/stats":
            return web.json_response(await store.stats(names))
        offset = int(request.query.get("offset", 0))
        if not 0 <= offset <= 2147483647:
            raise ValueError
        rows = await store.history(names, offset=offset)
        return web.json_response(
            [
                dict(
                    r._mapping,
                    state="Resolved" if r.closed else r.state or "Investigating",
                    priority=r.priority or 2,
                    source=r.source or "monitor",
                    topic=r.topic or "Connectivity",
                )
                for r in rows
            ]
        )

    async def receive(request):
        if request.content_type != "application/json":
            raise web.HTTPUnsupportedMediaType()
        data = await request.json()
        service = data["service"]
        topic = data.get("topic", "Connectivity")
        key = data["id"]
        if (
            service not in names
            or topic not in topics
            or not isinstance(key, str)
            or not 1 <= len(key) <= 100
        ):
            raise ValueError
        if request.path == "/tickets":
            body = data["body"]
            if not isinstance(body, str) or not 1 <= len(body.strip()) <= 500:
                raise ValueError
            number = await store.submit(
                service, topic, "integration", "report", body, key
            )
        else:
            if data["status"] not in ("down", "up"):
                raise ValueError
            number = await store.submit(
                service,
                topic,
                "integration",
                "webhook",
                key=service + "|" + key,
                recovered=data["status"] == "up",
            )
        return web.json_response({"incident": number})

    app = web.Application(middlewares=[guard], client_max_size=8192)
    app.router.add_get("/incidents", read)
    app.router.add_get("/stats", read)
    app.router.add_post("/webhook", receive)
    app.router.add_post("/tickets", receive)
    return app
