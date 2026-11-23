# ruff: noqa: E501  (the Markdown report is a long literal)
"""Poller benchmark (M6, ADR-035). LAB ONLY.

Starts a temporary simulator on a dedicated Docker network and runs the real poller
against a uniquely named scratch database, dropped at the end. The default workload is
50 nodes, 16 gauges per node, and a 60-second interval. Use ``--timeout-nodes`` to leave
the final addresses without agents.

    uv run python scripts/bench_poller.py --out FILE.md [--nodes 50] [--interval 60] [--cycles 5]

The M6 goal is "50 nodes at 60 s with no lag for 1 h": use ``--cycles 60`` for the full run."""

from __future__ import annotations

import argparse
import asyncio
import fcntl
import importlib.util
import json
import os
import platform
import resource
import signal
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter, defaultdict
from contextlib import ExitStack, suppress
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from ipaddress import IPv4Network
from itertools import pairwise
from pathlib import Path
from typing import TextIO
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
SCRATCH = f"ztnms_bench_{uuid4().hex[:12]}"
os.environ["ZTNMS_DB_NAME"] = SCRATCH
os.environ.setdefault("ZTNMS_DB_HOST", "127.0.0.1")

spec = importlib.util.spec_from_file_location("bench_snmp", ROOT / "scripts" / "bench_snmp.py")
if spec is None or spec.loader is None:
    raise SystemExit("cannot load scripts/bench_snmp.py")
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)

import asyncpg  # noqa: E402
from bench_cpu import PERIOD_S, CpuSampler, job_context  # noqa: E402
from bench_window import BenchmarkWindow  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import create_async_engine  # noqa: E402

from ztnms.core import inventory as inv  # noqa: E402
from ztnms.core.config import Settings  # noqa: E402
from ztnms.core.crypto import SecretBox  # noqa: E402
from ztnms.core.db import create_engine, create_session_factory  # noqa: E402
from ztnms.core.migrations import upgrade  # noqa: E402
from ztnms.core.models import CatalogItem, MonitoredItem  # noqa: E402
from ztnms.core.modules import load_modules  # noqa: E402
from ztnms.modules.poller.runner import PDU_SIZE, SYS_UPTIME, JobResult, NodeJob  # noqa: E402
from ztnms.modules.poller.worker import STATS_EVERY_S, Poller  # noqa: E402
from ztnms.modules.snmp.client import SnmpError, SnmpTiming  # noqa: E402


def numeric_oids(recording: Path, count: int) -> list[str]:
    """Select numeric values from the actual recording served by this node."""
    numeric = {"2", "65", "66", "67", "70"}
    oids = {}
    for line in recording.read_text(errors="replace").splitlines():
        parts = line.split("|", 2)
        if (
            len(parts) == 3
            and parts[1] in numeric
            and parts[0].startswith("1.3.6.1.2.1.")
            and parts[0] != SYS_UPTIME
        ):
            oids[parts[0]] = None
    if len(oids) < count:
        raise ValueError(f"{recording.name}: only {len(oids)} matching OIDs, need {count}")
    return list(oids)[:count]


def docker(*args: str, check: bool = True) -> None:
    subprocess.run(["docker", *args], check=check, stdout=subprocess.DEVNULL)


def isolated_addresses(count: int) -> tuple[str, str, list[str]]:
    if count <= 100:
        return "172.31.29.0/24", "172.31.29.9", [f"172.31.29.{30 + i}" for i in range(count)]
    subnet = IPv4Network("198.19.0.0/21")
    # Docker reserves .1 for its gateway. Keep the simulator and all targets distinct.
    addresses = [str(subnet.network_address + 256 * (i // 250) + i % 250 + 2) for i in range(count)]
    return str(subnet), str(subnet.network_address + 254), addresses


async def database_metrics(settings: Settings) -> dict[str, int]:
    # Instrumentation must not take a connection from the poller under test.
    conn = await asyncpg.connect(
        host=settings.db_host,
        port=settings.db_port,
        user=settings.db_user,
        password=settings.db_password.get_secret_value(),
        database=settings.db_name,
        timeout=5,
        command_timeout=5,
    )
    try:
        row = await conn.fetchrow("""
            SELECT pg_database_size(datname) AS bytes, xact_commit, xact_rollback,
                   blks_read, blks_hit, temp_bytes, deadlocks,
                   (SELECT count(*) FROM pg_stat_activity
                    WHERE datname = current_database() AND pid <> pg_backend_pid()) AS other_connections
            FROM pg_stat_database WHERE datname = current_database()
        """)
        if row is None:
            raise RuntimeError("scratch database metrics unavailable")
        return dict(row)
    finally:
        await conn.close()


async def admin(settings: Settings, sql: str) -> None:
    conn = await asyncpg.connect(
        host=settings.db_host,
        port=settings.db_port,
        user=settings.db_user,
        password=settings.db_password.get_secret_value(),
        database="postgres",
    )
    try:
        await conn.execute(sql)
    finally:
        await conn.close()


async def main(args: argparse.Namespace) -> int:
    settings = Settings()
    if settings.db_host not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("run the lab benchmark against a local PostgreSQL server")
    if args.profile_cpu and not args.shards:
        raise ValueError("--profile-cpu requires --shards")
    if args.shards and (args.live_lab or args.timeout_nodes or settings.poller_max_inflight % 4):
        raise ValueError(
            "shard comparison requires isolated responders and evenly divisible concurrency"
        )
    if not 0 <= args.timeout_nodes < args.nodes <= 1000:
        raise ValueError("require 0 <= timeout nodes < nodes <= 1000")
    if args.preflight_sample is not None and (
        args.live_lab or not 1 <= args.preflight_sample <= args.nodes - args.timeout_nodes
    ):
        raise ValueError("--preflight-sample requires 1 to all responsive isolated agents")
    if min(args.items, args.interval, args.cycles) < 1:
        raise ValueError("items, interval and cycles must be positive")
    lab_name = f"zt-{SCRATCH.replace('_', '-')}"
    root = args.recording_root.resolve()
    fixtures = [
        line.split()
        for line in (ROOT / "lab/topo/generated/nodes.conf").read_text().splitlines()
        if line.startswith("172.")
    ]
    if args.client_probe and not args.live_lab:
        raise ValueError("--client-probe requires --live-lab")
    if args.live_lab and (args.nodes != len(fixtures) or args.timeout_nodes):
        raise ValueError("the live topology lab baseline must use all eight existing agents")
    subnet, simulator_ip, planned_ips = isolated_addresses(args.nodes)
    if args.plan_only:
        if args.live_lab:
            raise ValueError("--plan-only describes only the isolated simulator")
        plan = {"subnet": subnet, "simulator": simulator_ip,
                "responsive": planned_ips[:args.nodes - args.timeout_nodes],
                "timeout": planned_ips[args.nodes - args.timeout_nodes:]}  # fmt: skip
        Path(args.out).write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")
        return 0
    nodes: list[tuple[str, str, str, list[str]]] = []
    responsive = args.nodes - args.timeout_nodes
    for i in range(args.nodes):
        live_ip, community, rec = fixtures[i % len(fixtures)]
        ip = live_ip if args.live_lab else planned_ips[i]
        nodes.append((ip, community, rec, numeric_oids(root / rec, args.items)))
    locks = [Path(tempfile.gettempdir()) / "zt-m16-bench-poller.lock"]
    if args.live_lab:
        locks.append(Path(tempfile.gettempdir()) / "zt-noc-lab-topology.lock")
    with ExitStack() as stack:
        for path in locks:
            fd = os.open(path, os.O_CREAT | os.O_RDONLY | os.O_NOFOLLOW, 0o600)
            stack.callback(os.close, fd)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.client_probe:
            return await measure_client(args, settings, nodes)
        return await run_isolated(
            args, settings, lab_name, root, nodes, responsive, subnet, simulator_ip
        )


async def run_isolated(
    args: argparse.Namespace,
    settings: Settings,
    lab_name: str,
    root: Path,
    nodes: list[tuple[str, str, str, list[str]]],
    responsive: int,
    subnet: str,
    simulator_ip: str,
) -> int:
    network_created = False
    container_created = False
    with tempfile.TemporaryDirectory(prefix="zt-bench-poller-") as directory:
        await admin(settings, f'CREATE DATABASE "{SCRATCH}"')
        try:
            if not args.live_lab:
                docker("network", "create", "--subnet", subnet, lab_name)
                network_created = True
                conf = Path(directory) / "nodes.conf"
                conf.write_text(
                    "".join(
                        f"{ip} {community} {rec}\n" for ip, community, rec, _ in nodes[:responsive]
                    )
                )
                scale_options = (
                    [
                        "--memory", "4g", "--cpus", "4",
                        "-e", "ZTNMS_SIMULATOR_FRESH_BRIDGE=1",
                        "-v", f"{ROOT / 'lab/snmpsim/entrypoint.sh'}:/usr/local/bin/zt-snmpsim-entrypoint:ro",
                    ]
                    if args.nodes > 100 else []
                )  # fmt: skip
                docker(
                    "run",
                    "-d",
                    "--pull",
                    "never",
                    "--name",
                    lab_name,
                    "--network",
                    lab_name,
                    "--ip",
                    simulator_ip,
                    "--cap-add",
                    "NET_ADMIN",
                    "-v",
                    f"{root}:/recordings:ro",
                    "-v",
                    f"{conf}:/etc/zt-lab/nodes.conf:ro",
                    *scale_options,
                    "zt-lab/snmpsim:1.2.2",
                )
                container_created = True
            await asyncio.to_thread(
                upgrade, settings, load_modules(["about", "snmp", "discovery", "poller"])
            )
            await bench.wait_ready(nodes[:responsive], limit_s=max(180, 3 * responsive))
            batch_size = 10 if responsive > 100 else 50
            preflight_timeout = settings.poller_timeout_s
            if responsive > 100:
                preflight_timeout = max(10, preflight_timeout)
            preflight_count = args.preflight_sample or responsive
            selected = [nodes[i * responsive // preflight_count] for i in range(preflight_count)]
            for start in range(0, preflight_count, batch_size):
                await asyncio.gather(
                    *(
                        probe(
                            ip,
                            community,
                            oids,
                            preflight_timeout,
                            settings.poller_retries,
                        )
                        for ip, community, _, oids in selected[start : start + batch_size]
                    )
                )
            print(f"PREFLIGHT {preflight_count}/{responsive} responding agents tested", flush=True)
            sim = "zt-lab-topo" if args.live_lab else lab_name
            return await measure(args, settings, nodes, responsive, sim)
        finally:
            try:
                if container_created:
                    docker("rm", "-f", lab_name)
                if network_created:
                    docker("network", "rm", lab_name)
            finally:
                await admin(settings, f'DROP DATABASE "{SCRATCH}" WITH (FORCE)')
            print("CLEANUP complete", flush=True)


async def probe(
    ip: str, community: str, oids: list[str], snmp_timeout: float, retries: int
) -> None:
    profile = bench.profile_for("v2c", community, "")
    async with bench.SnmpClient(ip, profile, timeout=snmp_timeout, retries=retries) as client:
        try:
            await client.get(oids[:PDU_SIZE])
        except SnmpError as exc:
            raise RuntimeError(f"SNMP preflight failed for {ip}: {exc}") from exc


async def measure_client(
    args: argparse.Namespace, settings: Settings, nodes: list[tuple[str, str, str, list[str]]]
) -> int:
    """Contrast a single request with eight concurrent requests, without DB writes."""

    async def query(mode: str, node: tuple[str, str, str, list[str]]) -> dict:
        ip, community, _, oids = node
        profile = bench.profile_for("v2c", community, "")
        started = time.monotonic()
        timing = SnmpTiming()
        client = bench.SnmpClient(
            ip,
            profile,
            timeout=settings.poller_timeout_s,
            retries=settings.poller_retries,
            timing=timing,
        )
        opened = time.monotonic()
        async with client:
            first = await client.get([SYS_UPTIME, *oids])
            first_finished = time.monotonic()
            cold = asdict(timing)
            second = await client.get([SYS_UPTIME, *oids])
            second_finished = time.monotonic()
        finished = time.monotonic()
        return {
            "mode": mode,
            "ip": ip,
            "engine_ms": 1000 * (opened - started),
            "cold": cold,
            "warm": {k: v - cold[k] for k, v in asdict(timing).items() if k.endswith("_ms")},
            "first_get_ms": 1000 * (first_finished - opened),
            "reused_get_ms": 1000 * (second_finished - first_finished),
            "close_ms": 1000 * (finished - second_finished),
            "missing_numeric": sum(
                data.get(oid) is None for data in (first, second) for oid in oids
            ),
            "missing_uptime": sum(data.get(SYS_UPTIME) is None for data in (first, second)),
        }

    output = Path(args.out)
    output.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    for _ in range(3):
        for node in nodes:
            rows.append(await query("serial", node))
        rows.extend(await asyncio.gather(*(query("concurrent", node) for node in nodes)))
    await asyncio.to_thread(output.write_text, "".join(json.dumps(row) + "\n" for row in rows))
    return 0


class ObservedPoller(Poller):
    def __init__(
        self, factory, settings: Settings, stream: TextIO, window: BenchmarkWindow
    ) -> None:
        super().__init__(factory, settings)
        self.stream = stream
        self.window = window
        self.rounds: dict[int, int] = {}
        self.last_round: dict[int, int] = {}
        self.active_peak = self.wait_peak = 0
        self.job_ids: dict[int, str] = {}

    def _admit(self, job: NodeJob) -> None:
        round_index = self.window.round_for(datetime.now(UTC), job.items[0].offset_s)
        if round_index is None or round_index <= self.last_round.get(job.node_id, -1):
            return
        self.last_round[job.node_id] = round_index
        self.rounds[id(job.trace)] = round_index
        self.job_ids[id(job.trace)] = uuid4().hex
        job.trace.snmp = SnmpTiming()
        self._event(job, "admitted")
        super()._admit(job)

    async def _one(self, job: NodeJob, queued_at: float) -> None:
        binding = job_context.set(self.job_ids[id(job.trace)])
        try:
            await super()._one(job, queued_at)
        finally:
            job_context.reset(binding)

    def _event(self, job: NodeJob, event: str, **details: object) -> None:
        at = datetime.now(UTC)
        append_json(
            self.stream,
            {
                "event": event,
                "job": self.job_ids[id(job.trace)],
                "at": at.isoformat(),
                "phase": self.window.phase(at),
                "round": self.rounds[id(job.trace)],
                "ip": job.host,
                "items": len(job.items),
                **details,
            },
        )

    def _finished(self, job: NodeJob, task: asyncio.Task[None]) -> None:
        try:
            if not job.trace.completed:
                self._event(
                    job,
                    "unfinished",
                    started_at=job.trace.started_at.isoformat() if job.trace.started_at else None,
                    failure=job.trace.failure
                    or ("cancelled" if task.cancelled() else "not attempted"),
                )
        finally:
            self.job_ids.pop(id(job.trace))
            self.rounds.pop(id(job.trace))
            super()._finished(job, task)

    async def _run_in_slot(self, job: NodeJob, reader, queued_at: float) -> None:
        self.active_peak = max(self.active_peak, self._active[job.kind] + 1)
        await super()._run_in_slot(job, reader, queued_at)

    async def tick(self) -> int:
        started = await super().tick()
        self.wait_peak = max(self.wait_peak, len(self.tasks) - sum(self._active.values()))
        return started

    def _record(self, job: NodeJob, res: JobResult) -> None:
        super()._record(job, res)
        timing = job.trace.snmp
        monotonic_now = time.monotonic()
        now = datetime.now(UTC)

        def utc_of(stamp: float | None) -> str | None:
            return (now + timedelta(seconds=stamp - monotonic_now)).isoformat() if stamp else None

        self._event(
            job,
            "completed",
            started_at=job.trace.started_at.isoformat() if job.trace.started_at else None,
            sql_started_at=str(res.sql_started_at) if res.sql_started_at else None,
            sql_committed_at=str(res.sql_committed_at) if res.sql_committed_at else None,
            next_due_at=str(res.next_due_at) if res.next_due_at else None,
            udp_sent_at=utc_of(timing.first_udp_at) if timing else None,
            udp_received_at=utc_of(timing.last_datagram_at) if timing else None,
            timeout_at=utc_of(timing.finished_at)
            if timing and res.failure_kind and res.failure_kind.value == "timeout"
            else None,
            samples=len(res.numeric),
            error=res.error,
            errors=res.errors,
            coalesced=res.coalesced,
            lag_s=res.lag_s,
            queue_ms=res.queue_ms,
            read_ms=res.read_ms,
            process_ms=res.process_ms,
            persist_ms=res.persist_ms,
            persist_finish_phase=self.window.phase(res.sql_committed_at)
            if res.sql_committed_at
            else None,
            wall_ms=res.wall_ms,
            pool_ms=res.pool_ms,
            sql_ms=res.sql_ms,
            commit_ms=res.commit_ms,
            snmp_client_ms=timing.client_ms if timing else 0,
            snmp_prepare_ms=timing.prepare_ms if timing else 0,
            snmp_network_wait_ms=timing.network_wait_ms if timing else 0,
            snmp_response_ms=timing.response_ms if timing else 0,
            snmp_dispatches=timing.dispatches if timing else 0,
            target_ms=timing.target_ms if timing else 0,
            transport_open_ms=timing.transport_open_ms if timing else 0,
            udp_dispatch_ms=timing.udp_dispatch_ms if timing else 0,
            udp_wait_ms=timing.udp_wait_ms if timing else 0,
            udp_sends=timing.udp_sends if timing else 0,
            udp_receives=timing.udp_receives if timing else 0,
            oldest_due_at=min(
                (item.due_at.isoformat() for item in job.items if item.due_at), default=None
            ),
        )


def append_json(stream: TextIO, data: dict) -> None:
    print(json.dumps(data), file=stream, flush=True)


def resource_snapshot(sim: str, db_container: str) -> dict:
    result = subprocess.run(
        ["docker", "stats", "--no-stream", "--format", "{{json .}}", db_container, sim],
        text=True,
        capture_output=True,
        check=True,
        timeout=15,
    )
    free = os.statvfs(ROOT)
    memory = {
        key: int(value.split()[0])
        for key, value in (
            line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines()
        )
    }
    return {
        "services": [json.loads(row) for row in result.stdout.splitlines() if row.strip()],
        "free_gib": round(free.f_bavail * free.f_frsize / 2**30, 2),
        "available_gib": round(memory["MemAvailable"] / 2**20, 2),
        "load": list(os.getloadavg()),
        "io_pressure": Path("/proc/pressure/io").read_text().splitlines(),
    }


def percentiles(values: list[float]) -> dict[str, float] | None:
    if not values:
        return None
    ordered = sorted(values)
    import math

    return {
        "p50": round(statistics.median(ordered), 4),
        "p95": round(ordered[math.ceil(0.95 * len(ordered)) - 1], 4),
        "p99": round(ordered[math.ceil(0.99 * len(ordered)) - 1], 4),
        "max": round(ordered[-1], 4),
    }


async def measure(
    args: argparse.Namespace,
    settings: Settings,
    nodes: list[tuple[str, str, str, list[str]]],
    responsive: int,
    sim: str,
) -> int:
    engine = create_engine(settings, pool_size=10)
    fac = create_session_factory(engine)
    box = SecretBox(settings.secret_key)
    async with fac() as db:
        site = await inv.save_site(db, site=None, name="bench")
        credentials = {}
        for ip, community, _recording, oids in nodes:
            if community not in credentials:
                credentials[community] = await inv.save_credential(
                    db,
                    box,
                    credential=None,
                    name=f"b-{community}",
                    version=inv.SnmpVersion.V2C,
                    community=community,
                )
            cred = credentials[community]
            node = await inv.create_node(
                db, mgmt_ip=ip, site_id=site.id, role=inv.NodeRole.PE,
                snmp_credential_id=cred.id,
            )  # fmt: skip
            for n, oid in enumerate(oids):
                ci = CatalogItem(
                    node_id=node.id, category="base", metric_key=f"bench.m{n}", instance=str(n),
                    oid=oid, value_type="gauge", suggested_interval_s=args.interval, attrs={},
                )  # fmt: skip
                db.add(ci)
                await db.flush()
                db.add(
                    MonitoredItem(
                        catalog_item_id=ci.id, interval_s=args.interval, enabled=True,
                        origin="manual",
                    )
                )  # fmt: skip
        await db.commit()
    if args.shards:
        await engine.dispose()
        return await compare_shards(args, settings, nodes, sim)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    jobs_path = out.with_suffix(".jobs.jsonl")
    host_path = out.with_suffix(".resources.jsonl")
    before = await database_metrics(settings)
    duration = args.cycles * args.interval
    print(
        f"START {datetime.now(UTC).isoformat()} {args.nodes} nodes, {args.items} items/node, "
        f"{args.timeout_nodes} timeouts, {duration} seconds",
        flush=True,
    )
    window, started = await anchor_window(engine, args.interval, args.cycles)
    await asyncio.sleep(max(0, started - time.monotonic()))
    cpu0 = time.process_time()
    ticks = 0
    stopped = None
    next_resource = started
    next_stats = started
    pending = None
    with jobs_path.open("w") as jobs, host_path.open("w") as resources:
        poller = ObservedPoller(fac, settings, jobs, window)
        try:
            while (now := time.monotonic()) - started < duration:
                await poller.tick()
                ticks += 1
                if now >= next_stats:
                    await poller.flush_stats()
                    next_stats = now + STATS_EVERY_S
                if now >= next_resource and pending is None:
                    pending = asyncio.create_task(
                        asyncio.to_thread(resource_snapshot, sim, args.db_container)
                    )
                    next_resource = now + 30
                if pending is not None and pending.done():
                    reading = pending.result()
                    pending = None
                    reading.update(
                        {
                            "second": round(now - started, 2),
                            "poller_rss_mib": round(
                                resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1
                            ),
                            "poller_active": sum(poller._active.values()),
                            "poller_waiting": len(poller.tasks) - sum(poller._active.values()),
                            "admitted_peak": poller.active_peak,
                            "waiting_peak": poller.wait_peak,
                            "poller_cpu_pct": round(
                                100 * (time.process_time() - cpu0) / max(1, now - started), 2
                            ),
                        }
                    )
                    try:
                        reading["postgres"] = await database_metrics(settings)
                    except (TimeoutError, OSError, asyncpg.PostgresError) as exc:
                        reading["postgres_error"] = type(exc).__name__
                    append_json(resources, reading)
                    if reading["free_gib"] < 10 or reading["available_gib"] < 4:
                        stopped = "guard: disk free below 10 GiB or available memory below 4 GiB"
                        break
                    if reading["load"][0] > 2 * (os.cpu_count() or 1):
                        stopped = "guard: one-minute load exceeds twice logical CPUs"
                        break
                await poller.wait_for_work()
        finally:
            if pending is not None:
                await pending
            await poller.drain()
            await poller.flush_stats()
            cache_metrics = poller.snmp_cache.metrics()
            poller.snmp_cache.close()
    trace = [json.loads(row) for row in jobs_path.read_text().splitlines()]
    job_data = [row for row in trace if row["event"] == "completed"]
    accounting = {}
    for group, targets in (
        ("responsive", {row[0] for row in nodes[:responsive]}),
        ("no_agent", {row[0] for row in nodes[responsive:]}),
    ):
        events = [row for row in trace if row["ip"] in targets]
        completed = [row for row in events if row["event"] == "completed"]
        accounting[group] = {
            "nominal_item_attempts": len(targets) * args.items * args.cycles,
            "admitted_jobs": sum(row["event"] == "admitted" for row in events),
            "admitted_items": sum(row["items"] for row in events if row["event"] == "admitted"),
            "started_jobs": sum(bool(row.get("started_at")) for row in events),
            "started_items": sum(row["items"] for row in events if row.get("started_at")),
            "completed_jobs": len(completed),
            "completed_items": sum(row["items"] for row in completed),
            "unfinished_jobs": sum(row["event"] == "unfinished" for row in events),
            "item_errors": sum(row["errors"] for row in completed),
            "persisted_samples": sum(row["samples"] for row in completed),
            "coalesced_item_deadlines": sum(row["coalesced"] for row in completed),
        }
    lags: list[float] = []
    samples = errors = 0
    async with fac() as db:
        rows = (
            await db.execute(
                text(
                    "SELECT lag_s, duration_ms, nodes, errors, samples FROM poller_cycle ORDER BY at"
                )
            )
        ).all()
        gap_rows = (
            await db.execute(
                text("""
            SELECT host(n.mgmt_ip), EXTRACT(EPOCH FROM time - previous)::float
            FROM (SELECT item_id, time, lag(time) OVER (PARTITION BY item_id ORDER BY time) AS previous
                  FROM sample) intervals
            JOIN catalog_item c ON c.id = intervals.item_id
            JOIN node n ON n.id = c.node_id
            WHERE previous IS NOT NULL
        """)
            )
        ).all()
        gaps = [gap for _host, gap in gap_rows]
        gaps_by_host = {}
        for host, gap in gap_rows:
            gaps_by_host.setdefault(host, []).append(gap)
        total = (await db.execute(text("SELECT count(*) FROM sample"))).scalar_one()
    after = await database_metrics(settings)
    weighted_duration_ms = jobs = 0
    for lag, dur, nodes_polled, err, smp in rows:
        lags.append(float(lag))
        weighted_duration_ms += int(dur) * int(nodes_polled)
        jobs += int(nodes_polled)
        errors += int(err)
        samples += int(smp)
    async with fac() as db:
        kinds = (
            await db.execute(
                text(
                    "SELECT COALESCE(last_error, 'ok') AS e, count(*) FROM monitored_item "
                    "GROUP BY 1 ORDER BY 2 DESC LIMIT 6"
                )
            )
        ).all()
    breakdown = "; ".join(f"{e}: {n}" for e, n in kinds)
    elapsed = time.monotonic() - started
    cpu = (time.process_time() - cpu0) / elapsed * 100
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    async with fac() as db:
        n_items = (await db.execute(text("SELECT count(*) FROM monitored_item"))).scalar_one()
    expected = responsive * args.items * args.cycles
    expected_timeouts = args.timeout_nodes * args.items * args.cycles
    db_delta = {key: after[key] - before[key] for key in before}
    sample_pct = 100 * total / max(expected, 1)
    metrics = {
        "protocol": "SNMP v2c",
        "spread_starts": settings.poller_spread_starts,
        "accounting": accounting,
        "snmp_cache": cache_metrics,
        "interval_s": args.interval,
        "elapsed_s": round(elapsed, 2),
        "duration_s": duration,
        "nodes": args.nodes,
        "items_per_node": args.items,
        "node_manifest": [
            {"ip": ip, "recording": rec, "oids": oids, "responds": i < responsive}
            for i, (ip, _community, rec, oids) in enumerate(nodes)
        ],
        "expected_responsive_samples": expected,
        "expected_timeout_attempts": expected_timeouts,
        "samples": total,
        "sample_pct": round(sample_pct, 3),
        "errors": errors,
        "attempted_items": sum(j["items"] for j in job_data),
        "expected_unattempted_items": max(
            0, args.nodes * args.items * args.cycles - sum(j["items"] for j in job_data)
        ),
        "cadence_s": percentiles(gaps),
        "cadence_by_node": {host: percentiles(values) for host, values in gaps_by_host.items()},
        "cadence_buckets": {
            str(bound): sum(gap <= bound for gap in gaps)
            for bound in (45, 50, 55, 60, 65, 70, 75, 80, 90, 120)
        },
        "cadence_points": len(gaps),
        "phases": {
            key: percentiles([job[key] for job in job_data])
            for key in (
                "lag_s",
                "queue_ms",
                "read_ms",
                "process_ms",
                "persist_ms",
                "wall_ms",
                "snmp_client_ms",
                "snmp_prepare_ms",
                "snmp_network_wait_ms",
                "snmp_response_ms",
                "target_ms",
                "transport_open_ms",
                "udp_dispatch_ms",
                "udp_wait_ms",
                "pool_ms",
                "sql_ms",
                "commit_ms",
            )
        },
        "response_phases": {
            status: percentiles(
                [job["read_ms"] for job in job_data if bool(job["error"]) == failed]
            )
            for status, failed in (("ok", False), ("failed", True))
        },
        "postgres_delta": db_delta,
        "cpu_pct_one_core": round(cpu, 2),
        "rss_peak_mib": round(rss, 1),
        "active_peak": poller.active_peak,
        "waiting_peak": poller.wait_peak,
        "pdu_size": PDU_SIZE,
        "timeout_s": settings.poller_timeout_s,
        "preflight_targets": args.preflight_sample or responsive,
        "retries": settings.poller_retries,
        "limit": settings.poller_max_inflight,
        "stopped": stopped,
    }
    out.with_suffix(".json").write_text(json.dumps(metrics, indent=2) + "\n")

    report = f"""# Poller benchmark (M6)

Generado {datetime.now(UTC):%Y-%m-%d %H:%M} UTC en `{platform.node()}` (laboratorio, no producción).

- Nodos simulados: **{args.nodes}** con **{n_items}** ítems activos en total (snmpsim, una sesión SNMP v2c por nodo y ronda)
- **{args.items} ítems/nodo**; **{args.timeout_nodes}/{args.nodes} nodos sin agente** en IPs de la red aislada.
- Intervalo: **{args.interval} s**, rondas teóricas: **{args.cycles}** ({elapsed / 60:.1f} min)
- Muestras escritas: **{total}** de ~{expected} esperadas ({sample_pct:.0f} %);
  errores de ítem: **{errors}**, frente a **{expected_timeouts}** intentos teóricos sobre nodos sin agente.
- Muestras contabilizadas por el poller: **{samples}**.
- Configuración: concurrencia SNMP **{settings.poller_max_inflight}**, timeout **{settings.poller_timeout_s} s**, reintentos **{settings.poller_retries}**; {ticks} ticks.
- Variación en la base temporal (PostgreSQL, contadores acumulados): **{db_delta}**.
- Último estado de los ítems: {breakdown}
- Atraso máximo (segundos de retraso respecto del vencimiento de un ítem):
  **{max(lags, default=0):.1f} s** (mediana de los máximos por ventana {statistics.median(lags) if lags else 0:.1f} s)
- Duración de lectura aproximada por trabajo de nodo: **{weighted_duration_ms / max(jobs, 1):.0f} ms** (media de ventanas ponderada por sus {jobs} trabajos)
- Proceso del poller (este benchmark): CPU media **{cpu:.1f} %** de un núcleo, RSS máx. **{rss:.0f} MB**

El objetivo de M6 es 50 nodos a 60 s sin atraso durante 1 h (`--cycles 60`). Una corrida corta valida
la mecánica y el orden de magnitud; no sustituye a la corrida larga.
"""
    Path(args.out).write_text(report, encoding="utf-8")
    print(report)
    await engine.dispose()
    return 2 if stopped or sample_pct < 90 else 0


async def anchor_window(engine, interval_s: int, rounds: int) -> tuple[BenchmarkWindow, float]:
    lead = 8
    start = time.monotonic() + lead
    window = BenchmarkWindow(datetime.now(UTC) + timedelta(seconds=lead), interval_s, rounds)
    async with engine.begin() as conn:
        await conn.execute(
            text("UPDATE monitored_item SET poll_slot_at = :slot"), {"slot": window.previous_slot}
        )
    if time.monotonic() >= start:
        raise RuntimeError("anchoring exceeded the warmup window")
    return window, start


async def shard_process(
    db_name: str,
    index: int,
    limit: int,
    start: float,
    window: BenchmarkWindow,
    out: Path,
) -> None:
    settings = Settings(db_name=db_name, poller_shard=f"{index}/4", poller_max_inflight=limit)
    if settings.db_host not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("shard workers require PostgreSQL on loopback")
    pool_size = 3 if index < 2 else 2
    engine = create_async_engine(
        settings.database_url, pool_size=pool_size, max_overflow=5 - pool_size, pool_pre_ping=True
    )
    factory = create_session_factory(engine)
    cpu0 = time.process_time()
    profile = CpuSampler() if os.getenv("ZT_BENCH_PROFILE_CPU") == "1" else None
    admissions: list[float] = []
    try:
        with out.with_suffix(".jobs.jsonl").open("w") as jobs:
            poller = ObservedPoller(factory, settings, jobs, window)
            await asyncio.sleep(max(0, start - time.monotonic()))
            next_stats = start
            if profile is not None:
                profile.__enter__()
            active, queued, ticks = 0, 0, 0
            try:
                while (now := time.monotonic()) < start + window.interval_s * window.rounds:
                    before_tick = time.monotonic()
                    await poller.tick()
                    admissions.append((time.monotonic() - before_tick) * 1000)
                    ticks += 1
                    active = max(active, sum(poller._active.values()))
                    queued = max(queued, len(poller.tasks) - sum(poller._active.values()))
                    if now >= next_stats:
                        await poller.flush_stats()
                        next_stats = now + STATS_EVERY_S
                    await poller.wait_for_work()
            finally:
                await poller.drain()
                await poller.flush_stats()
                poller.snmp_cache.close()
            out.write_text(
                json.dumps(
                    {
                        "cpu_seconds": time.process_time() - cpu0,
                        "peak_rss_mib": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
                        "active_peak": active,
                        "waiting_peak": max(queued, poller.wait_peak),
                        "ticks": ticks,
                        "admission_wall_ms": percentiles(admissions),
                    }
                )
            )
    finally:
        if profile is not None:
            profile.__exit__()
            out.with_suffix(".cpu.json").write_text(
                json.dumps(
                    {
                        "period_s": PERIOD_S,
                        "phases": profile.phases,
                        "functions": profile.functions.most_common(50),
                        "jobs": profile.jobs,
                    }
                )
                + "\n"
            )
        await engine.dispose()


async def compare_shards(
    args: argparse.Namespace,
    settings: Settings,
    nodes: list[tuple[str, str, str, list[str]]],
    sim: str,
) -> int:
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    duration = args.interval * args.cycles
    count = 4
    limit = settings.poller_max_inflight // count
    paths = [out.parent / f"{out.stem}-shard-{index}.json" for index in range(count)]
    before = await database_metrics(settings)
    anchor_engine = create_engine(settings, pool_size=1)
    try:
        window, start = await anchor_window(anchor_engine, args.interval, args.cycles)
    finally:
        await anchor_engine.dispose()
    children = []
    errors = []
    resources = []
    try:
        for index, path in enumerate(paths):
            children.append(
                await asyncio.create_subprocess_exec(
                    sys.executable,
                    __file__,
                    "--run-shard",
                    settings.db_name,
                    str(index),
                    str(limit),
                    str(start),
                    window.start.isoformat(),
                    str(window.interval_s),
                    str(window.rounds),
                    str(path),
                    env={**os.environ, "ZT_BENCH_PROFILE_CPU": str(int(args.profile_cpu))},
                )
            )
        while any(child.returncode is None for child in children):
            try:
                reading = await asyncio.to_thread(resource_snapshot, sim, args.db_container)
                reading["postgres_connections"] = (await database_metrics(settings))[
                    "other_connections"
                ]
                resources.append(reading)
                if reading["free_gib"] < 10 or reading["available_gib"] < 4:
                    errors.append("resource guard")
                    break
            except (OSError, subprocess.SubprocessError) as exc:
                errors.append(type(exc).__name__)
                break
            await asyncio.sleep(5)
    finally:
        for child in children:
            if child.returncode is None:
                with suppress(ProcessLookupError):
                    child.terminate()
        await asyncio.gather(*(child.wait() for child in children))
    after = await database_metrics(settings)
    engine = create_engine(settings, pool_size=1)
    try:
        async with engine.connect() as conn:
            persisted = dict(
                (
                    await conn.execute(
                        text("""
                SELECT host(n.mgmt_ip), count(*) FROM sample s
                JOIN catalog_item c ON c.id = s.item_id JOIN node n ON n.id = c.node_id
                GROUP BY 1
            """)
                    )
                ).all()
            )
            cadence = (
                await conn.execute(
                    text("""
                SELECT owner, EXTRACT(EPOCH FROM time - previous)::float FROM (
                    SELECT n.id % :shards AS owner, s.time,
                    lag(s.time) OVER (PARTITION BY item_id ORDER BY s.time) AS previous
                    FROM sample s JOIN catalog_item c ON c.id=s.item_id
                    JOIN node n ON n.id=c.node_id
                ) AS periods WHERE previous IS NOT NULL
            """),
                    {"shards": count},
                )
            ).all()
            owners = dict(
                (
                    await conn.execute(
                        text("SELECT host(mgmt_ip), id % :shards FROM node"), {"shards": count}
                    )
                ).all()
            )
            duplicates = await conn.scalar(
                text("""
                SELECT COALESCE(sum(n - 1), 0) FROM (
                    SELECT count(*) AS n FROM sample GROUP BY item_id, time HAVING count(*) > 1
                ) AS repeats
            """)
            )
    finally:
        await engine.dispose()
    by_shard = []
    if set(owners) != {node[0] for node in nodes}:
        raise RuntimeError("shard ownership differs from the benchmark fixture")
    all_events = []
    for index, path in enumerate(paths):
        log = path.with_suffix(".jobs.jsonl")
        events = [json.loads(row) for row in log.read_text().splitlines()] if log.exists() else []
        all_events.extend(events)
        summary = shard_summary(
            events,
            [ip for ip, owner in owners.items() if owner == index],
            persisted,
            [gap for owner, gap in cadence if owner == index],
        )
        summary.update(json.loads(path.read_text()) if path.exists() else {})
        summary.update(
            exit=children[index].returncode,
            shard=index,
            scheduled_jobs=summary["targets"] * args.cycles,
            expected=summary["targets"] * args.items * args.cycles,
            foreign_jobs=sum(
                owners[event["ip"]] != index for event in events if event["event"] == "admitted"
            ),
        )
        by_shard.append(summary)
    total = shard_summary(all_events, list(owners), persisted, [gap for _owner, gap in cadence])
    total.update(
        scheduled_jobs=len(nodes) * args.cycles,
        expected=len(nodes) * args.items * args.cycles,
        cpu_seconds=sum(row.get("cpu_seconds", 0) for row in by_shard),
        sum_peak_rss_mib=sum(row.get("peak_rss_mib", 0) for row in by_shard),
    )
    reports = {
        "shards": by_shard,
        "total": total,
        "duplicate_samples": int(duplicates or 0),
        "postgres_delta": {key: after[key] - before[key] for key in before},
        "resource_snapshots": resources,
        "errors": errors,
        "duration_s": duration,
        "profile_cpu": args.profile_cpu,
        "window_start": window.start.isoformat(),
        "window_end": window.end.isoformat(),
        "total_max_inflight": limit * count,
        "postgres_pool_budget": {"persistent": 10, "overflow": 10},
    }
    payload = json.dumps(reports, indent=2)
    out.write_text(payload + "\n")
    print(payload, flush=True)
    passed = (
        not errors
        and all(row["exit"] == 0 and not row["foreign_jobs"] for row in by_shard)
        and not duplicates
        and not total["overlapping_jobs"]
        and 0 not in total["coverage_by_samples"]
        and total["persisted"] >= total["expected"] * 0.9
    )
    return 0 if passed else 2


def shard_summary(
    events: list[dict], targets: list[str], persisted: dict[str, int], cadence: list[float]
) -> dict:
    completed = [event for event in events if event["event"] == "completed"]
    started = [event for event in events if event.get("started_at")]
    ranges = defaultdict(list)
    for event in started:
        end = event.get("sql_committed_at")
        if end:
            ranges[event["ip"]].append(
                (datetime.fromisoformat(event["started_at"]), datetime.fromisoformat(end))
            )
    overlaps = 0
    for points in ranges.values():
        points.sort()
        overlaps += sum(current[0] < prior[1] for prior, current in pairwise(points))
    return {
        "targets": len(targets),
        "admitted": sum(e["event"] == "admitted" for e in events),
        "started": len(started),
        "completed": len(completed),
        "admitted_items": sum(e["items"] for e in events if e["event"] == "admitted"),
        "started_items": sum(e["items"] for e in started),
        "completed_items": sum(e["items"] for e in completed),
        "drained_jobs": sum(e.get("phase") == "drain" for e in completed),
        "drained_samples": sum(e["samples"] for e in completed if e.get("phase") == "drain"),
        "persisted": sum(persisted.get(ip, 0) for ip in targets),
        "coverage_by_samples": dict(
            sorted(Counter(persisted.get(ip, 0) for ip in targets).items())
        ),
        "cadence_s": percentiles(cadence),
        "overlapping_jobs": overlaps,
        "errors": sum(e["errors"] for e in completed),
        "timeouts": sum(bool(e["timeout_at"]) for e in completed)
        + sum("timeout" in str(e.get("failure", "")).lower() for e in events),
        "phases": {
            key: percentiles([e[key] for e in completed])
            for key in (
                "lag_s",
                "queue_ms",
                "snmp_prepare_ms",
                "snmp_network_wait_ms",
                "snmp_response_ms",
                "udp_dispatch_ms",
                "process_ms",
                "pool_ms",
                "sql_ms",
                "commit_ms",
            )
        },
    }


if __name__ == "__main__":
    if len(sys.argv) == 10 and sys.argv[1] == "--run-shard":
        _, _, db, ix, cap, start, anchor, interval, rounds, out = sys.argv
        if not db.startswith("ztnms_bench_"):
            sys.exit("shard workers require a scratch database")
        window = BenchmarkWindow(datetime.fromisoformat(anchor), int(interval), int(rounds))
        asyncio.run(shard_process(db, int(ix), int(cap), float(start), window, Path(out)))
        sys.exit(0)
    ap = argparse.ArgumentParser()
    ap.add_argument("--nodes", type=int, default=50)
    ap.add_argument("--items", type=int, default=16)
    ap.add_argument("--timeout-nodes", type=int, default=0)
    ap.add_argument("--interval", type=int, default=60)
    ap.add_argument("--cycles", type=int, default=5)
    ap.add_argument("--out", required=True)
    ap.add_argument("--recording-root", type=Path, default=ROOT / "lab" / "recordings")
    ap.add_argument("--live-lab", action="store_true")
    ap.add_argument(
        "--plan-only",
        action="store_true",
        help="write isolated target addresses without Docker or SNMP",
    )
    ap.add_argument(
        "--client-probe",
        action="store_true",
        help="write the read-only SNMP client comparison as JSONL",
    )
    ap.add_argument(
        "--profile-cpu",
        action="store_true",
        help="sample process CPU by phase and job",
    )
    ap.add_argument("--shards", action="store_true", help="compare isolated shard workers")
    ap.add_argument("--db-container", default="zt-db")
    ap.add_argument("--preflight-sample", type=int, help="sample evenly spaced isolated agents")
    ap.add_argument("--exit-file", type=Path, help="atomic exit status written after cleanup")
    args = ap.parse_args()
    signal.signal(signal.SIGTERM, lambda *_: signal.raise_signal(signal.SIGINT))
    code = 1
    try:
        code = asyncio.run(main(args))
    except KeyboardInterrupt:
        code = 130
    finally:
        if args.exit_file:
            temporary = args.exit_file.with_suffix(".tmp")
            temporary.write_text(f"{code}\n", encoding="utf-8")
            temporary.replace(args.exit_file)
    sys.exit(code)
