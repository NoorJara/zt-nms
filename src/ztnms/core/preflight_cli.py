"""``ztnms preflight``: the command ``install.sh`` runs (in the NEW image, against the OLD database).

Modes (one per run):

* analyze (default): read the previous database, print the report, keep a copy in ``--dir``;
* ``--ack ID --by NAME``: accept exactly that report. The database is read again; if the result is
  not the report with that id, or the stored report is older than the validity window, nothing is
  accepted. An acceptance grants no access: it records that the administrator was informed;
* ``--post REFERENCE``: after the update, compare what works now with what the preflight foresaw.

Exit codes: 0 compatible · 20 loss or concrete risk · 40 incomplete · 50 (``--post``) update applied
with a confirmed loss · 21 acceptance rejected.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import re
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import asyncpg

from ztnms.core import preflight as pf
from ztnms.core.migrations import MIGRATIONS_DIR
from ztnms.core.preflight_reader import read_snapshot

VALID_SECONDS = 24 * 3600
EXIT_REJECTED = 21
_ID = re.compile(r"^[0-9a-f]{16}$")

SECRET_NAMES = ("password", "secret", "community", "token", "private")


def target_revision() -> int:
    """The newest core migration this version carries (files ``NNNN_name.py``)."""
    numbers = [
        int(p.name[:4])
        for p in Path(str(MIGRATIONS_DIR)).glob("versions/[0-9][0-9][0-9][0-9]_*.py")
    ]
    return max(numbers)


def target_version() -> str:
    from ztnms import __version__

    return __version__


def _write_private(path: Path, data: dict[str, Any]) -> None:
    """The directory is a mount owned by the application user: the file is read-only for it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    tmp.chmod(0o400)
    os.replace(tmp, path)


def assert_no_secrets(text: str) -> None:
    """A report is built only from non-secret columns; this is the last line of defence."""
    lowered = text.lower()
    for word in SECRET_NAMES:
        if f'"{word}' in lowered:
            raise RuntimeError(f"el informe contiene un campo «{word}»: no se emite")


async def _analyze(old_version: str | None) -> pf.Report:
    conn = await asyncpg.connect(
        host=os.environ.get("ZTNMS_DB_HOST", "zt-db"),
        port=int(os.environ.get("ZTNMS_DB_PORT", "5432")),
        user=os.environ["ZTNMS_DB_USER"],
        password=os.environ.get("ZTNMS_DB_PASSWORD", ""),
        database=os.environ.get("ZTNMS_DB_NAME", "ztnms"),
        timeout=15,
        server_settings={"default_transaction_read_only": "on"},
    )
    try:
        snap = await read_snapshot(conn, version=old_version)
    finally:
        await conn.close()
    return pf.analyze(
        snap,
        old_version=old_version,
        target_version=target_version(),
        target_revision=target_revision(),
    )


def _incomplete_report(reason: str, old_version: str | None) -> pf.Report:
    return pf.Report(
        source={"version": old_version or "desconocida", "schema": None},
        target={"version": target_version(), "schema": target_revision()},
        config={},
        findings=[],
        totals=dict.fromkeys(pf.SEVERITY_ORDER, 0) | {"destinations": 0},
        exit_code=pf.EXIT_INCOMPLETE,
        incomplete=[reason],
        destinations=[],
    )


def analyze_or_incomplete(old_version: str | None) -> pf.Report:
    try:
        return asyncio.run(_analyze(old_version))
    except (OSError, asyncpg.PostgresError, asyncpg.InterfaceError, TimeoutError) as exc:
        # the message of a connection error carries no password, but keep it generic anyway
        return _incomplete_report(
            f"no se pudo leer la base anterior ({type(exc).__name__}); no se cambió nada",
            old_version,
        )


def render_text(report: pf.Report) -> str:
    data = report.to_json()
    lines = [
        f"Chequeo previo a actualizar zt-nms {data['source']['version']} → {data['target']['version']}",
        f"Informe {data['report_id']} · esquema {data['source']['schema']} → {data['target']['schema']}",
        "",
    ]
    t = data["totals"]
    lines.append(
        f"Destinos revisados: {t['destinations']} · pérdidas previstas: {t['loss']} · "
        f"riesgos: {t['risk']} · pendientes que ya existían: {t['existing']}"
    )
    for text in data["incomplete"]:
        lines.append(f"EVALUACIÓN INCOMPLETA: {text}")
    labels = {"loss": "PÉRDIDA", "risk": "RIESGO", "existing": "YA PENDIENTE", "info": "INFO"}
    for f in data["findings"]:
        lines.append("")
        lines.append(f"[{labels[f['severity']]}] {f['message']}")
        lines.append(
            f"   Permiso configurado: {'sí' if f['configured'] else 'no'} · actividad observada: "
            f"{ {'yes': 'sí', 'no': 'no', 'unknown': 'sin dato'}[f['observed']] } · evidencia: {f['evidence']}"
        )
        if f["note"]:
            lines.append(f"   Nota: {f['note']}")
        lines.append(f"   Cómo regularizarlo: {f['fix']}")
    lines.append("")
    verdict = {
        pf.EXIT_COMPATIBLE: "Compatible: se puede actualizar sin pérdida nueva.",
        pf.EXIT_LOSS: (
            "Hay pérdida prevista o riesgo: la actualización se detiene hasta que un administrador "
            f"acepte este informe (./install.sh --ack-impact {data['report_id']}). Aceptar no otorga acceso."
        ),
        pf.EXIT_INCOMPLETE: "Evaluación incompleta: no se actualiza hasta poder leer la base anterior.",
    }[data["exit_code"]]
    lines.append(verdict)
    return "\n".join(lines)


def render_post(result: dict[str, Any], coverage: dict[str, Any]) -> str:
    def block(title: str, items: list[dict[str, Any]]) -> list[str]:
        out = [f"{title}: {len(items)}"]
        out += [f"   - {i['purpose']} · nodo {i['node_id']} · {i['target']}" for i in items]
        return out

    lines = [f"Comparación tras actualizar (informe previo {result['reference_report']})"]
    lines += block("Pérdidas previstas (ya avisadas)", result["foreseen"])
    lines += block(
        "Pérdidas inesperadas (el chequeo previo no las detectó: es un fallo de éste)",
        result["unexpected"],
    )
    lines += block(
        "Pendientes por falta de evidencia o que ya lo estaban", result["pending_no_evidence"]
    )
    if result.get("removed"):
        lines += block(
            "Destinos de nodos retirados desde el informe previo (no cuentan)", result["removed"]
        )
    lines.append(
        "Cobertura de monitoreo (independiente de la salud técnica de los servicios): "
        + ", ".join(f"{k} {v['operative']}/{v['total']}" for k, v in coverage.items())
    )
    lines.append(
        "Nota: un trap espontáneo puede tardar; que no haya llegado ninguno no prueba una falla. "
        "Re-evaluar sin reinstalar: ./install.sh --recheck"
    )
    return "\n".join(lines)


def coverage_of(
    report: pf.Report, reference: Mapping[str, Any] | None = None
) -> dict[str, dict[str, int]]:
    """Configured coverage over the union of what the reference listed and what is listed now, so a
    destination that the new rules stopped listing still counts in the total (and not as working)."""
    cur = {d["key"]: d for d in report.destinations}
    rows = dict(cur)
    present = set(report.node_ids)
    for d in (reference or {}).get("destinations", []):
        if d["key"] not in rows and d["node_id"] in present:
            rows[d["key"]] = {**d, "after": False}
    cov: dict[str, dict[str, int]] = {}
    for d in rows.values():
        c = cov.setdefault(d["purpose"], {"operative": 0, "total": 0})
        c["total"] += 1
        c["operative"] += 1 if d["after"] else 0
    return cov


def reference_matches_its_id(reference: Mapping[str, Any]) -> bool:
    """The stored «before» must still say what its id says: neither its body nor its destinations
    may have been edited or truncated (a different file is not evidence)."""
    rows = reference.get("destinations")
    if not isinstance(rows, list):
        return False
    try:
        if pf.destinations_digest(rows) != reference.get("destinations_digest"):
            return False
    except (KeyError, TypeError):
        return False
    body = {
        k: reference.get(k)
        for k in (
            "destinations_digest",
            "schema",
            "source",
            "target",
            "config",
            "findings",
            "incomplete",
        )
    }
    canon = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(canon.encode()).hexdigest()[:16] == reference.get("report_id")


def reference_usable(reference: Mapping[str, Any]) -> bool:
    """A «before» file this version can compare against: its id, schema and destinations agree."""
    return (
        bool(_ID.match(str(reference.get("report_id", ""))))
        and reference.get("schema") == pf.SCHEMA_VERSION
        and reference_matches_its_id(reference)
    )


def reference_error(directory: Path, report_id: str) -> str | None:
    """Why ``before-<id>.json`` cannot be the reference of this report (None = usable)."""
    reference = load_report(directory / f"before-{report_id}.json")
    if reference is None:
        return "no existe o no se puede leer el informe «antes» de ese informe"
    if reference.get("report_id") != report_id or not reference_usable(reference):
        return "el informe «antes» está incompleto, alterado o es de otra versión del chequeo"
    return None


def post_exit_code(result: Mapping[str, Any], *, accepted: bool) -> int:
    """50 = the update is applied and access was lost. Right after an accepted update only the
    UNEXPECTED losses count (the administrator already acknowledged the foreseen ones); a later
    ``--recheck`` has no acceptance in hand and reports every confirmed loss."""
    lost = result["unexpected"] if accepted else result["confirmed_loss"]
    return pf.EXIT_APPLIED_WITH_LOSS if lost else pf.EXIT_COMPATIBLE


def load_report(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def cmd_preflight(args: argparse.Namespace) -> int:
    directory = Path(args.dir)
    if getattr(args, "verify_current", None):
        return _verify_current(args.verify_current, args.old_version)
    if getattr(args, "check_reference", None):
        why = (
            reference_error(directory, args.check_reference)
            if _ID.match(args.check_reference)
            else "identificador inválido"
        )
        if why:
            print(f"Sin referencia utilizable: {why}.", file=sys.stderr)
            return pf.EXIT_INCOMPLETE
        return 0
    if args.post:
        reference = load_report(Path(args.post))
        if reference is None or not reference_usable(reference):
            print(
                "No hay un informe previo válido con el que comparar: evaluación incompleta.",
                file=sys.stderr,
            )
            return pf.EXIT_INCOMPLETE
        # after the update the new rules are the only ones: «before» and «after» are the same
        current = analyze_or_incomplete(target_version())
        if current.exit_code == pf.EXIT_INCOMPLETE:
            print("\n".join(current.incomplete), file=sys.stderr)
            return pf.EXIT_INCOMPLETE
        try:
            result = pf.compare_after(reference, current)
        except (pf.AmbiguousReportError, KeyError, TypeError) as exc:
            print(f"Evaluación incompleta: referencia mal formada ({exc!r}).", file=sys.stderr)
            return pf.EXIT_INCOMPLETE
        if reference.get("destinations") and not result["reference_nodes_left"]:
            print(
                "Evaluación incompleta: el inventario actual no contiene ninguno de los nodos del "
                "informe previo; no se puede decir que fueron retirados a propósito.",
                file=sys.stderr,
            )
            return pf.EXIT_INCOMPLETE
        result["coverage"] = coverage_of(current, reference)
        result["technical_health"] = (
            "los servicios los comprueba el instalador (healthcheck de Docker)"
        )
        text = json.dumps(result, sort_keys=True)
        assert_no_secrets(text)
        _write_private(directory / f"post-{reference['report_id']}.json", result)
        print(
            json.dumps(result, indent=2, sort_keys=True)
            if args.format == "json"
            else render_post(result, result["coverage"])
        )
        return post_exit_code(result, accepted=args.accepted)

    report = analyze_or_incomplete(args.old_version)
    body = report.to_json()
    assert_no_secrets(json.dumps(body))
    if args.ack:
        return _acknowledge(args, directory, report)
    if report.exit_code != pf.EXIT_INCOMPLETE:
        # the stored copy carries the time (outside the id) so a late acceptance can be refused
        _write_private(
            directory / f"report-{report.report_id}.json",
            {**body, "generated_at": int(time.time())},
        )
        _write_private(directory / f"before-{report.report_id}.json", body)
        _write_private(directory / "latest.json", {"report_id": report.report_id})
    print(
        json.dumps(body, indent=2, sort_keys=True) if args.format == "json" else render_text(report)
    )
    return report.exit_code


def _verify_current(report_id: str, old_version: str | None) -> int:
    """Right before the first change: is the state still the one that was reviewed and accepted?"""
    if not _ID.match(report_id):
        print("Identificador de informe inválido.", file=sys.stderr)
        return EXIT_REJECTED
    current = analyze_or_incomplete(old_version)
    if current.exit_code == pf.EXIT_INCOMPLETE:
        print("\n".join(current.incomplete), file=sys.stderr)
        return pf.EXIT_INCOMPLETE
    if current.report_id != report_id:
        print(
            f"El estado cambió mientras se preparaba la actualización (informe aceptado "
            f"{report_id}, ahora {current.report_id}): no se migró nada.",
            file=sys.stderr,
        )
        return EXIT_REJECTED
    return 0


def _acknowledge(args: argparse.Namespace, directory: Path, current: pf.Report) -> int:
    if not _ID.match(args.ack):
        print("Identificador de informe inválido.", file=sys.stderr)
        return EXIT_REJECTED
    if current.exit_code == pf.EXIT_INCOMPLETE:
        print(
            "Evaluación incompleta: no se acepta un informe de una corrida anterior.",
            file=sys.stderr,
        )
        return pf.EXIT_INCOMPLETE
    stored = load_report(directory / f"report-{args.ack}.json")
    if stored is None:
        print(
            "No existe ese informe: genérelo con --preflight y revíselo antes de aceptarlo.",
            file=sys.stderr,
        )
        return EXIT_REJECTED
    if int(time.time()) - int(stored.get("generated_at", 0)) > VALID_SECONDS:
        print(
            "El informe venció (más de 24 h): vuelva a generarlo con --preflight.", file=sys.stderr
        )
        return EXIT_REJECTED
    if current.report_id != args.ack:
        print(
            f"El estado cambió desde ese informe (ahora es el {current.report_id}): revíselo y acéptelo de nuevo.",
            file=sys.stderr,
        )
        return EXIT_REJECTED
    why = reference_error(directory, args.ack)
    if why:
        print(f"No se acepta: {why}. Vuelva a generar el chequeo con --preflight.", file=sys.stderr)
        return pf.EXIT_INCOMPLETE
    record = {
        "report_id": current.report_id,
        "accepted_by": args.by or "desconocido",
        "accepted_at": int(time.time()),
        "target_version": current.target["version"],
        "covers": [
            {
                "finding": f["id"],
                "severity": f["severity"],
                "purpose": f["purpose"],
                "node_id": f["node_id"],
                "target": f["target"],
            }
            for f in current.findings
            if f["severity"] in ("loss", "risk")
        ],
        "grants_access": False,
    }
    ack_path = directory / f"ack-{current.report_id}.json"
    if ack_path.exists():  # the first acceptance is the record: never overwrite who accepted what
        print(
            f"El informe {current.report_id} ya estaba aceptado: se conserva el registro original."
        )
        return 0
    _write_private(ack_path, record)
    print(
        f"Impacto aceptado por {record['accepted_by']} para el informe {current.report_id} "
        f"({len(record['covers'])} hallazgo(s)). No se otorgó ningún acceso."
    )
    return 0


def add_parser(sub: Any) -> None:
    p = sub.add_parser(
        "preflight", help="check, before updating, which CLI access and traps would be lost"
    )
    p.add_argument("--format", choices=("text", "json"), default="text")
    p.add_argument("--old-version", default=None, help="version of the installation being updated")
    p.add_argument("--dir", default=os.environ.get("ZTNMS_PREFLIGHT_DIR", "/preflight"))
    p.add_argument("--ack", metavar="REPORT_ID", default=None)
    p.add_argument("--by", default=None, help="who accepts the impact (with --ack)")
    p.add_argument(
        "--verify-current",
        metavar="REPORT_ID",
        default=None,
        help="exit 21 unless the state read now still gives that report id (last check before migrating)",
    )
    p.add_argument(
        "--check-reference",
        metavar="REPORT_ID",
        default=None,
        help="exit 40 unless before-<id>.json is a usable reference of that report",
    )
    p.add_argument("--post", metavar="REFERENCE", default=None, help="compare after the update")
    p.add_argument(
        "--accepted",
        action="store_true",
        help="with --post: the loss was foreseen and accepted; only an unexpected loss exits 50",
    )
    p.set_defaults(func=lambda _settings, _modules, args: cmd_preflight(args), needs_modules=False)


def main(argv: Sequence[str] | None = None) -> int:  # pragma: no cover - thin wrapper
    parser = argparse.ArgumentParser(prog="ztnms preflight")
    sub = parser.add_subparsers(dest="command", required=True)
    add_parser(sub)
    args = parser.parse_args(["preflight", *(argv or sys.argv[1:])])
    return int(cmd_preflight(args))


# ruff: noqa: E501  (user-facing Spanish sentences read better on one line)
