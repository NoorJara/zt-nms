# ruff: noqa: F811, E501
"""Audit #2: what a command key may be used FOR (console, item, discovery) is enforced in
``cli.service`` before any connection is opened. A simulated transport counts connections and
records every line sent, so «zero connections» and «only these commands» are shown, not assumed."""

from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.integration.test_ssh_hostkeys import SITE, SPEC, _node, fac  # noqa: F401
from ztnms.core import cli_items
from ztnms.core.cli_spec import USES, AllowedCommand, CliRefusedError, CliSpec
from ztnms.core.config import Settings
from ztnms.core.custom_items import CustomItemError
from ztnms.core.models import Node
from ztnms.modules.cli import service
from ztnms.modules.discovery.profiles import default_profiles_dir, load_catalog
from ztnms.modules.poller.runner import NodeJob, PollItem
from ztnms.modules.poller.worker import Poller
from ztnms.modules.topology.lldp import collect_node

LLDP_OUTPUT = (Path(__file__).parents[1] / "fixtures/cli/huawei_vrp/lldp_neighbor.txt").read_text()
PROMPT = "<dev>"


class FakeTransport:
    """A device that answers each line with its output and the prompt (an SSH shell)."""

    eol = "\r"

    def __init__(self, net: "FakeNetwork") -> None:
        self.net = net
        self.buf = PROMPT  # the exec prompt: the session starts logged in (SSH)

    async def read(self, wait_s: float) -> str:
        out, self.buf = self.buf, ""
        return out

    async def write(self, data: str) -> None:
        line = data.rstrip("\r\n")
        if line == " ":
            return
        self.net.sent.append(line)
        self.buf = f"{line}\n{self.net.outputs.get(line, 'ok')}\n{PROMPT}"

    def write_secret(self, data: str) -> None:
        self.net.sent.append(data.rstrip("\r\n"))

    async def close(self) -> None:
        self.net.closed += 1


class FakeNetwork:
    def __init__(self) -> None:
        self.connections = 0
        self.closed = 0
        self.sent: list[str] = []
        self.outputs = {"display lldp neighbor": LLDP_OUTPUT, "display version": "VRP version"}

    async def open(
        self, access: Any, settings: Any, host: str, check: Any, before_password: Any
    ) -> FakeTransport:
        self.connections += 1
        return FakeTransport(self)


@pytest.fixture
def net(monkeypatch: pytest.MonkeyPatch) -> FakeNetwork:
    n = FakeNetwork()
    monkeypatch.setattr(service, "_open", n.open)
    service.reset_limits()
    return n


async def _run(
    fac: async_sessionmaker[AsyncSession],
    settings: Settings,
    node_id: int,
    keys: list[str],
    use: str,
    spec: CliSpec = SPEC,
) -> list[service.CommandResult]:  # type: ignore[assignment]
    async with fac() as db:
        node = await db.get(Node, node_id)
        assert node is not None
        return await service.run_commands(db, settings, node, spec, keys, use=use, audit=False)


async def test_a_key_allowed_for_lldp_works_from_the_discovery_and_is_refused_from_an_item(
    fac: async_sessionmaker[AsyncSession], settings: Settings, net: FakeNetwork
) -> None:
    async with fac() as db:
        node = await _node(db, settings, 22)
        await db.commit()
    # the discovery: the LLDP collector uses its key, exactly the session setup, the command and quit
    summary = await collect_node(fac, settings, node.id)
    assert summary.new >= 1  # the neighbours of the sample output were stored
    assert net.connections == 1
    assert net.sent == ["screen-length 0 temporary", "display lldp neighbor", "quit"]
    # an item may not point at the collector's command: refused before the connection
    net.connections, net.sent = 0, []
    with pytest.raises(CliRefusedError, match="not authorized for item"):
        await _run(fac, settings, node.id, ["lldp_neighbors"], "item")
    assert net.connections == 0  # ZERO connections in the rejected case
    assert net.sent == []
    assert "lldp_neighbors" not in cli_items.offered(SPEC)  # and the screen does not offer it
    with pytest.raises(CustomItemError):
        cli_items.validate(SPEC, "vecinos", "lldp_neighbors", r"(\d+)", "valor", "gauge", "", "300")
    # an item that already referenced it (defined before this rule) is refused by the poller too
    old = NodeJob(
        node.id, "127.0.0.1", None,
        [PollItem(1, 1, "cli:1", "gauge", "x", {"cli_key": "lldp_neighbors", "cli_regex": r"(\d+)", "cli_mode": "valor"}, source="cli")],
        3.0, 0, kind="cli",
    )  # fmt: skip
    reading = await Poller(fac, settings)._cli_read(old)
    assert reading.ok is False
    assert reading.error is not None
    assert "comando rechazado" in reading.error
    assert net.connections == 0
    # what stays authorized keeps working: the console may run it (it is in the web menu)...
    res = await _run(fac, settings, node.id, ["lldp_neighbors"], "console")
    assert res[0].ok
    assert net.connections == 1
    # ...and an ordinary command works as an item, and is refused for the discovery
    net.connections, net.sent = 0, []
    assert (await _run(fac, settings, node.id, ["version"], "item"))[0].ok
    assert net.sent == ["screen-length 0 temporary", "display version", "quit"]
    net.connections = 0
    with pytest.raises(CliRefusedError, match="not authorized for discovery"):
        await _run(fac, settings, node.id, ["version"], "discovery")
    assert net.connections == 0


async def test_a_key_removed_from_the_profile_stops_working_even_if_an_item_names_it(
    fac: async_sessionmaker[AsyncSession], settings: Settings, net: FakeNetwork
) -> None:
    async with fac() as db:
        node = await _node(db, settings, 22)
        await db.commit()
    assert SPEC is not None
    retired = SPEC.model_copy(
        update={"allowed": {k: v for k, v in SPEC.allowed.items() if k != "version"}}
    )
    with pytest.raises(CliRefusedError, match="not in the allowed list"):
        await _run(fac, settings, node.id, ["version"], "item", spec=retired)
    assert net.connections == 0


def test_the_uses_of_every_profile_follow_the_command_and_can_be_widened_or_narrowed() -> None:
    catalog = load_catalog(default_profiles_dir())
    seen_parser = False
    for profile in catalog.profiles:
        spec = profile.cli
        if spec is None:
            continue
        for key, cmd in spec.allowed.items():
            uses = cmd.resolved_uses
            if cmd.params:
                assert uses == {"console"}, key  # a command with parameters is only for the console
            elif cmd.value:
                assert uses == {"live"}, key  # a value read on demand (chat, SAFE console): ADR-094
            elif cmd.parser:
                seen_parser = True
                assert uses == {"console", "discovery"}, key  # a collector's command: not an item
            else:
                assert uses == {"console", "item"}, key
    assert seen_parser  # at least one profile has a collector's command (LLDP)
    base = {"command": "display version"}
    assert AllowedCommand(**base).resolved_uses == {
        "console",
        "item",
    }  # what is authorized today is kept
    assert AllowedCommand(**base, uses=["console"]).resolved_uses == {"console"}  # narrowed
    assert AllowedCommand(**base, web=False).resolved_uses == {"item"}
    assert AllowedCommand(
        **base, parser="x.y", uses=["console", "item", "discovery"]
    ).resolved_uses == {"console", "item", "discovery"}  # widened on purpose
    assert "live" in USES  # the on-demand use exists but is never granted by default
    with pytest.raises(ValidationError):
        AllowedCommand(**base, uses=["console", "ssh"])
    with pytest.raises(ValidationError, match="only for the console"):
        CliSpec(
            read_verb="display", prompt_regex=">$", config_prompt_regex=r"\]$",
            allowed={"xx": AllowedCommand(command="display x {i}", params={"i": "interface"}, uses=["item"])},
        )  # fmt: skip
