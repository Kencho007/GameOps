import asyncio
import json
import re
from urllib.parse import urlsplit

import aiohttp


def parse_services(raw):
    data = json.loads(raw)
    if not isinstance(data, dict) or not 1 <= len(data) <= 12:
        raise ValueError("Configure 1–12 services")
    for name, item in data.items():
        if not re.fullmatch(r"[\w .:-]{1,36}", name) or not name.strip():
            raise ValueError("Invalid service name")
        kind, url = endpoint(item)
        target = urlsplit(url)
        if (
            kind not in ("http", "fivem", "redm", "ragemp", "altv", "tcp")
            or target.scheme not in (("tcp",) if kind == "tcp" else ("http", "https"))
            or not target.hostname
            or target.username is not None
            or target.port == 0
            or (kind == "tcp" and not target.port)
        ):
            raise ValueError("Invalid endpoint")
    return data


def endpoint(item):
    if isinstance(item, str):
        return "http", item
    if not isinstance(item, dict) or not isinstance(item.get("url"), str):
        raise TypeError
    return item["type"], item["url"]


async def probe(session, item):
    kind, url = endpoint(item)
    try:
        async with asyncio.timeout(5):
            if kind == "tcp":
                target = urlsplit(url)
                _, writer = await asyncio.open_connection(target.hostname, target.port)
                writer.close()
                await writer.wait_closed()
                return True
            async with session.get(url, allow_redirects=False) as response:
                if not 200 <= response.status < 300:
                    return False
                if kind == "http":
                    return True
                try:
                    await response.content.readexactly(65537)
                    return False
                except asyncio.IncompleteReadError as exc:
                    data = json.loads(exc.partial)
                if not isinstance(data, dict):
                    return False
                if kind in ("fivem", "redm"):
                    return isinstance(data.get("vars"), dict)
                return data.get("online") is True
    except (aiohttp.ClientError, OSError, ValueError, RecursionError):
        return False
