"""SNMP client benchmark (ADR on the SNMP library). LAB ONLY.

Starts a temporary container ``zt-lab-bench`` (zt-lab/snmpsim image) on zt-lab-sim with N
simulated nodes on 172.31.10.40.. (one snmpsim engine each, real recordings in rotation, plus one
v3 user per node with an explicit context), then measures from this host the CPU, memory and
latency of the pysnmp client polling N nodes x 20 OIDs, for v2c and v3 authPriv, and writes a
Markdown report.

    uv run python scripts/bench_snmp.py [--nodes 50] [--cycles 20] [--out FILE.md]
"""

from __future__ import annotations

import argparse
import asyncio
import platform
import resource
import statistics
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

import pysnmp

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ztnms.core.inventory import (  # noqa: E402
    AuthProtocol,
    PrivProtocol,
    SecurityLevel,
    SnmpVersion,
    profile_from_fields,
)
from ztnms.modules.snmp.client import SnmpClient  # noqa: E402

CONTAINER = "zt-lab-bench"
NETWORK = "zt-lab-sim"
BASE = 40  # 172.31.10.40 .. (static range .2-.127; .30 is zt-lab-neo4j, do not start below 31)
RECORDINGS = [
    "librenms/vrp_ne8000-m8.snmprec",
    "librenms/vrp_5720.snmprec",
    "librenms/vrp_ce12804-entity.snmprec",
    "librenms/vrp_ne.snmprec",
    "librenms/iosxe_asr920.snmprec",
    "librenms/raisecom-ros.snmprec",
    "librenms/ericsson-ipos_ssr8020.snmprec",
    "librenms/ericsson-tn_tn.snmprec",
    "synthetic/generic-linux.snmprec",
]
V3_AUTH, V3_PRIV = "zt-bench-auth-1", "zt-bench-priv-1"


def oids_from(recording: Path, count: int = 20) -> list[str]:
    """First `count` numeric OIDs of the interfaces subtrees (realistic polling targets)."""
    picked = []
    for line in recording.read_text(errors="replace").splitlines():
        oid = line.split("|", 1)[0]
        if oid.startswith(("1.3.6.1.2.1.2.2.1.", "1.3.6.1.2.1.31.1.1.1.")):
            picked.append(oid)
            if len(picked) == count:
                break
    if len(picked) < count:  # fall back to any OIDs
        picked += [
            line.split("|", 1)[0] for line in recording.read_text(errors="replace").splitlines()
        ]
    return picked[:count]


def start_lab(n: int, workdir: Path) -> list[tuple[str, str, str, list[str]]]:
    nodes = []
    lines = []
    for i in range(n):
        ip = f"172.31.10.{BASE + i}"
        rec = RECORDINGS[i % len(RECORDINGS)]
        community = f"zt-bench-{i:02d}"
        v3 = f"v3:ztbench{i:02d}:SHA256:{V3_AUTH}:AES:{V3_PRIV}"
        lines.append(f"{ip} {community} {rec} {v3}")
        nodes.append(
            (ip, community, f"ztbench{i:02d}", oids_from(ROOT / "lab" / "recordings" / rec))
        )
    conf = workdir / "nodes.conf"
    conf.write_text("\n".join(lines) + "\n")
    subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True, check=False)
    subprocess.run(
        [
            "docker",
            "run",
            "-d",
            "--name",
            CONTAINER,
            "--network",
            NETWORK,
            "--ip",
            "172.31.10.9",
            "--cap-add",
            "NET_ADMIN",
            "-v",
            f"{ROOT / 'lab' / 'recordings'}:/recordings:ro",
            "-v",
            f"{conf}:/etc/zt-lab/nodes.conf:ro",
            "zt-lab/snmpsim:1.2.2",
        ],
        check=True,
        capture_output=True,
    )
    return nodes


def stop_lab() -> None:
    subprocess.run(["docker", "rm", "-f", CONTAINER], capture_output=True, check=False)


async def wait_ready(nodes: list[tuple[str, str, str, list[str]]], limit_s: float = 180) -> None:
    deadline = time.monotonic() + limit_s
    ip, community, _, _ = nodes[-1]
    profile = profile_from_fields(name="ready", version=SnmpVersion.V2C, community=community)
    while time.monotonic() < deadline:
        try:
            async with SnmpClient(ip, profile, timeout=2, retries=0) as c:
                await c.get(["1.3.6.1.2.1.1.2.0"])
            return
        except Exception:  # snmpsim needs time to start
            await asyncio.sleep(3)
    raise SystemExit("bench lab did not become ready")


def profile_for(version: str, community: str, user: str):  # type: ignore[no-untyped-def]
    if version == "v2c":
        return profile_from_fields(name="bench", version=SnmpVersion.V2C, community=community)
    return profile_from_fields(
        name="bench",
        version=SnmpVersion.V3,
        username=user,
        security_level=SecurityLevel.AUTH_PRIV,
        auth_protocol=AuthProtocol.SHA256,
        auth_key=V3_AUTH,
        priv_protocol=PrivProtocol.AES128,
        priv_key=V3_PRIV,
        context_name=community,
    )


async def run(
    version: str, nodes: list[tuple[str, str, str, list[str]]], cycles: int
) -> dict[str, float]:
    clients = [
        SnmpClient(ip, profile_for(version, community, user), timeout=3, retries=1)
        for ip, community, user, _ in nodes
    ]
    oid_lists = [oids for *_, oids in nodes]
    errors = 0

    async def poll(client: SnmpClient, oids: list[str]) -> None:
        nonlocal errors
        try:
            await client.get(oids)
        except Exception:  # counted and reported
            errors += 1

    await asyncio.gather(*(poll(c, o) for c, o in zip(clients, oid_lists, strict=True)))  # warm-up
    errors = 0
    walls, cpus = [], []
    for _ in range(cycles):
        cpu0, wall0 = time.process_time(), time.perf_counter()
        await asyncio.gather(*(poll(c, o) for c, o in zip(clients, oid_lists, strict=True)))
        cpus.append(time.process_time() - cpu0)
        walls.append(time.perf_counter() - wall0)
    for c in clients:
        c.close()
    return {
        "cycles": cycles,
        "nodes": len(nodes),
        "wall_p50": statistics.median(walls),
        "wall_max": max(walls),
        "cpu_per_cycle": statistics.mean(cpus),
        "errors": errors,
    }


def report(results: dict[str, dict[str, float]], n: int, rss_mb: float) -> str:
    lines = [
        f"# Benchmark del cliente SNMP — {datetime.now(UTC):%Y-%m-%d}",
        "",
        f"- Librería: pysnmp {pysnmp.__version__} (asyncio), Python {platform.python_version()}, "
        f"{platform.machine()}; un `SnmpClient` (SnmpEngine propio) por nodo.",
        f"- Laboratorio: {n} nodos snmpsim (un motor por nodo, grabaciones reales en rotación), "
        "20 OIDs por nodo en una sola PDU GET; todos los nodos en paralelo por ciclo.",
        "- CPU medida en el proceso cliente (`time.process_time`), no en el simulador.",
        f"- Memoria máxima del proceso cliente: {rss_mb:.0f} MB.",
        "",
        "| Versión | Ciclos | Latencia ciclo p50 | Máx. | CPU por ciclo | CPU a 60 s | Errores |",
        "|---|---|---|---|---|---|---|",
    ]
    for version, r in results.items():
        lines.append(
            f"| {version} | {r['cycles']:.0f} | {r['wall_p50'] * 1000:.0f} ms "
            f"| {r['wall_max'] * 1000:.0f} ms | {r['cpu_per_cycle'] * 1000:.0f} ms "
            f"| {r['cpu_per_cycle'] / 60 * 100:.2f} % de 1 núcleo | {r['errors']:.0f} |"
        )
    lines += [
        "",
        "Proyección lineal de CPU del cliente (20 OIDs por nodo cada 60 s):",
        "",
        "| Nodos | v2c (núcleos) | v3 authPriv (núcleos) |",
        "|---|---|---|",
    ]
    for total in (500, 2000, 10000):
        cells = [
            f"{results[v]['cpu_per_cycle'] / results[v]['nodes'] * total / 60:.2f}"
            for v in ("v2c", "v3")
        ]
        lines.append(f"| {total} | {cells[0]} | {cells[1]} |")
    return "\n".join(lines) + "\n"


async def amain(args: argparse.Namespace) -> None:
    with tempfile.TemporaryDirectory(dir=ROOT / "dist") as tmp:
        nodes = start_lab(args.nodes, Path(tmp))
        try:
            await wait_ready(nodes)
            results = {v: await run(v, nodes, args.cycles) for v in ("v2c", "v3")}
        finally:
            stop_lab()
    rss_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    text = report(results, args.nodes, rss_mb)
    print(text)
    if args.out:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text)
        print(f"report written to {out}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--nodes", type=int, default=50)
    parser.add_argument("--cycles", type=int, default=20)
    parser.add_argument("--out", default="")
    asyncio.run(amain(parser.parse_args()))


if __name__ == "__main__":
    main()
