"""M3 done-criterion: every OID of every lab recording translates OID -> name -> OID.

With only the shipped IETF set, vendor OIDs resolve to their closest known ancestor
(``SNMPv2-SMI::enterprises.2011...``) and still round-trip. When the LibreNMS reference is present
(development only), the vendor MIBs are imported from it like an installation would (folder import)
and the object-level coverage per vendor tree is reported.
"""

from pathlib import Path

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncEngine

from ztnms.core.db import create_session_factory
from ztnms.modules.mibdb.imports import MibdbSettings, claim_next, process_import, queue_upload
from ztnms.modules.mibdb.models import MibImport
from ztnms.modules.mibdb.resolver import MibIndex, load_index
from ztnms.modules.mibdb.store import load_builtin

ROOT = Path(__file__).resolve().parents[2]
RECORDINGS = ROOT / "lab" / "recordings"
REFERENCE = ROOT / "lab" / "reference" / "librenms" / "mibs"
# Trees of the shipped standard modules: every object there must resolve to its own definition.
STANDARD = ("1.3.6.1.2.1.1.", "1.3.6.1.2.1.2.", "1.3.6.1.2.1.31.", "1.3.6.1.2.1.47.",
            "1.3.6.1.2.1.99.", "1.3.6.1.2.1.4.", "1.3.6.1.2.1.14.", "1.3.6.1.2.1.15.",
            "1.3.6.1.2.1.10.166.", "1.3.6.1.2.1.25.")  # fmt: skip
VENDORS = {"huawei": "1.3.6.1.4.1.2011.", "raisecom": "1.3.6.1.4.1.8886.",
           "ericsson": "1.3.6.1.4.1.193.", "lldp": "1.0.8802.1.1.2."}  # fmt: skip


def recording_oids() -> list[str]:
    oids: set[str] = set()
    for path in RECORDINGS.rglob("*.snmprec"):
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            oid = line.split("|", 1)[0].strip()
            if oid and oid[0].isdigit():
                oids.add(oid)
    return sorted(oids)


def object_level(index: MibIndex, oid: str) -> bool:
    r = index.resolve(oid)
    return r.node.kind == "objecttype" and r.node.nodetype in ("scalar", "column")


def coverage(index: MibIndex, oids: list[str], prefix: str) -> tuple[int, int]:
    subset = [o for o in oids if o.startswith(prefix)]
    return sum(object_level(index, o) for o in subset), len(subset)


async def _index(engine: AsyncEngine) -> MibIndex:
    async with create_session_factory(engine)() as db:
        return await load_index(db)


async def test_every_recorded_oid_round_trips(engine: AsyncEngine) -> None:
    await load_builtin(create_session_factory(engine), None)
    oids = recording_oids()
    assert len(oids) > 1000, "lab recordings missing (make lab-fetch)"
    index = await _index(engine)
    failures = []
    for oid in oids:
        label = index.resolve(oid).label
        if index.to_oid(label) != oid:
            failures.append((oid, label))
    assert failures == []
    standard_hits = standard_total = 0
    for prefix in STANDARD:
        hits, total = coverage(index, oids, prefix)
        standard_hits += hits
        standard_total += total
    print(f"\nstandard trees: {standard_hits}/{standard_total} OIDs resolve to their object")
    assert standard_total > 500
    assert standard_hits == standard_total


@pytest.mark.skipif(not REFERENCE.is_dir(), reason="LibreNMS reference MIBs not present (dev only)")
async def test_vendor_coverage_with_mibs_imported_from_the_reference(engine: AsyncEngine) -> None:
    factory = create_session_factory(engine)
    await load_builtin(factory, None)
    async with factory() as db:
        await db.execute(delete(MibImport).where(MibImport.status.in_(("pending", "running"))))
        for folder in ("huawei", "raisecom", "ericsson"):
            db.add(MibImport(kind="folder", label=folder, status="pending"))
        # LLDP-MIB (IEEE) is a single file at the reference root: uploaded like a user would.
        await queue_upload(db, [("LLDP-MIB", (REFERENCE / "LLDP-MIB").read_bytes())], None)
        await db.commit()
    settings = MibdbSettings(import_dir=str(REFERENCE))
    while (imp_id := await claim_next(factory)) is not None:
        await process_import(factory, imp_id, settings)
    index = await _index(engine)
    oids = recording_oids()
    lines = []
    for vendor, prefix in VENDORS.items():
        hits, total = coverage(index, oids, prefix)
        lines.append(f"{vendor}: {hits}/{total}")
        for oid in oids:
            if oid.startswith(prefix):
                assert index.to_oid(index.resolve(oid).label) == oid
    print("\nobject-level coverage with imported vendor MIBs: " + ", ".join(lines))
    huawei_hits, huawei_total = coverage(index, oids, VENDORS["huawei"])
    assert huawei_hits / huawei_total > 0.8
