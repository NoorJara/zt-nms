#!/usr/bin/env python3
"""Walk the web interface in one language and list the texts that are still in Spanish.

Signs in as a temporary administrator (removed at the end), follows the links of the pages that read
only (GET), and reports every visible text that still looks Spanish, with the pages that show it.
Needs the development database (``make up``) and the settings of ``.env``.

    uv run python scripts/i18n_crawl.py [--lang en] [--max-pages 300]
"""

from __future__ import annotations

import argparse
import asyncio
import collections
import html
import re
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fastapi.testclient import TestClient
from i18n_extract import looks_spanish

from ztnms.core import auth
from ztnms.core.config import get_settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import AppUser
from ztnms.core.roles import UserRole
from ztnms.web.app import create_app

SKIP = re.compile(
    r"^/(logout|static|api|health|ui/language|ui/i18n)|/(delete|borrar|run|export|download|stop|"
    r"cancel|start|apply|restore|rotate|backup-now|probe|test|rediscover|confirm)\b|"
    r"\.(png|svg|css|js|csv|xlsx|json|tar|gz|zip|dump)(\?|$)",
    re.I,
)
TEXT = re.compile(r">([^<>]{3,})<")
ATTR = re.compile(r'\b(?:title|placeholder|aria-label|alt)="([^"]{3,})"')


def visible_texts(page: str) -> list[str]:
    page = re.sub(r"<(script|style)\b.*?</\1>", "", page, flags=re.S | re.I)
    page = re.sub(r"<!--.*?-->", "", page, flags=re.S)
    found = [html.unescape(m.group(1)) for m in TEXT.finditer(page)]
    found += [html.unescape(m.group(1)) for m in ATTR.finditer(page)]
    return [re.sub(r"\s+", " ", t).strip() for t in found if t.strip()]


async def _make_user(name: str, password: str) -> None:
    engine = create_engine(get_settings(), pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await auth.create_user(db, name, password, UserRole.ADMIN, must_change_password=False)
            await db.commit()
    finally:
        await engine.dispose()


async def _drop_user(name: str) -> None:
    from sqlalchemy import delete

    engine = create_engine(get_settings(), pool_size=1)
    try:
        async with create_session_factory(engine)() as db:
            await db.execute(delete(AppUser).where(AppUser.username == name))
            await db.commit()
    finally:
        await engine.dispose()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--lang", default="en")
    ap.add_argument("--max-pages", type=int, default=300)
    args = ap.parse_args()
    name = "i18ncrawl_" + secrets.token_hex(3)
    password = "Zt-" + secrets.token_urlsafe(18)
    asyncio.run(_make_user(name, password))
    seen: dict[str, list[str]] = collections.defaultdict(list)
    visited: set[str] = set()
    try:
        with TestClient(create_app(), follow_redirects=True) as client:
            client.cookies.set("ztnms_lang", args.lang)
            page = client.get("/login").text
            token = re.search(r'name="(?:csrf_token|login_csrf)" value="([^"]+)"', page)
            client.post(
                "/login",
                data={"username": name, "password": password, "login_csrf": token and token[1]},
            )
            queue = ["/"]
            while queue and len(visited) < args.max_pages:
                url = queue.pop(0)
                if url in visited or SKIP.search(url):
                    continue
                visited.add(url)
                r = client.get(url)
                if r.status_code != 200 or "text/html" not in r.headers.get("content-type", ""):
                    continue
                for t in visible_texts(r.text):
                    if looks_spanish(t):
                        seen[t].append(url)
                for href in re.findall(r'href="(/[^"#]*)"', r.text):
                    href = html.unescape(href)
                    if href not in visited and not SKIP.search(href):
                        queue.append(href)
    finally:
        asyncio.run(_drop_user(name))
    print(f"{len(visited)} pages, {len(seen)} texts still in Spanish")
    for text, urls in sorted(seen.items(), key=lambda kv: -len(kv[1])):
        print(f"{len(urls):3d}  {text[:140]}   [{urls[0]}]")
    return 0


if __name__ == "__main__":
    sys.exit(main())
