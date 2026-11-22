import asyncio
import json
from urllib.parse import urlsplit

from fastapi import Request
from sqlalchemy import text

from ztnms.core.auth import SessionInfo
from ztnms.core.models import AppUser, UserSession
from ztnms.core.roles import UserRole
from ztnms.web import app as web_app
from ztnms.web import deps


async def skip_boot_record(_state):
    pass


web_app._record_module_state = skip_boot_record
app = web_app.create_app()


async def readonly_db(request: Request):
    async with deps.get_state(request).session_factory() as db:
        await db.execute(text("SET TRANSACTION READ ONLY"))
        yield db


async def visual_user(request: Request):
    request.state.viewer = deps.Viewer(
        user_id=0,
        username="Vista de verificación",
        role=UserRole.OPERATOR,
        must_change_password=False,
        csrf_token="",
    )
    return SessionInfo(
        AppUser(
            id=0, username="Vista de verificación", role="operator", must_change_password=False
        ),
        UserSession(csrf_token=""),
    )


app.dependency_overrides[deps.get_db] = readonly_db
app.dependency_overrides[deps.optional_session] = visual_user


async def render_path(url):
    path = urlsplit(url)
    complete = False
    response = {"body": b""}

    async def receive():
        nonlocal complete
        if not complete:
            complete = True
            return {"type": "http.request", "body": b"", "more_body": False}
        await asyncio.Event().wait()

    async def send(message):
        if message["type"] == "http.response.start":
            assert message["status"] == 200, (path.path, message["status"])
            response["headers"] = {
                key.decode(): value.decode()
                for key, value in message["headers"]
                if key in (b"content-type", b"content-security-policy")
            }
        if message["type"] == "http.response.body":
            response["body"] += message.get("body", b"")

    await app(
        {
            "type": "http",
            "http_version": "1.1",
            "asgi": {"version": "3.0", "spec_version": "2.4"},
            "method": "GET",
            "scheme": "http",
            "path": path.path,
            "root_path": "",
            "query_string": path.query.encode(),
            "headers": [(b"host", b"127.0.0.1")],
            "server": ("127.0.0.1", 8480),
            "client": ("127.0.0.1", 63000),
        },
        receive,
        send,
    )
    response["body"] = response["body"].decode()
    return response


async def main():
    async with app.router.lifespan_context(app):
        await capture_pages()


async def capture_pages():
    pages = {}
    graph_path = "/api/v1/topology/graph?isolated=1&view=map"

    async def capture(path):
        pages[path] = await render_path(path)

    for path in ("/m/topology/", graph_path):
        await capture(path)
    graph = json.loads(pages[graph_path]["body"])
    managed = [n["data"] for n in graph["elements"]["nodes"] if n["data"].get("node_id")]
    for node in managed:
        await capture(f"/m/topology/panel/node/{node['node_id']}")
    for item in graph["elements"]["edges"]:
        edge = item["data"]
        if edge.get("neighbour_id"):
            await capture(f"/m/topology/panel/link/{edge['neighbour_id']}")
        elif edge.get("link_id"):
            await capture(f"/m/topology/panel/descriptor/{edge['link_id']}")
    print(
        "VISUAL_SNAPSHOT "
        + json.dumps({"pages": pages, "managed": len(managed)}, ensure_ascii=False)
    )


asyncio.run(main())
