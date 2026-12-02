# ruff: noqa: E501
"""SEC-01: audit records in a stored correlation report reach only who may read the audit. The
report is written the way earlier versions stored it (audits inside). SYNTHETIC data."""

from sqlalchemy import delete

from tests.integration.webtools import client_for, login, make_user, run
from ztnms.core.config import Settings
from ztnms.core.db import create_engine, create_session_factory
from ztnms.core.models import Alert
from ztnms.core.modules import load_modules
from ztnms.core.roles import UserRole
from ztnms.modules.alerting import service

MODS = load_modules(["about", "snmp", "discovery", "alerting"])
SECRET_WHO = "tw-auditado.sintetico"
STORED = {
    "verdict": "uncertain", "headline": "Informe guardado antes (sintético)", "cause": "Causa no determinada.",
    "what": [], "readings": [], "pro": [], "con": [], "dependency": [], "safe_route": "", "checks_first": [],
    "missing": [], "guide": None, "window": [None, None], "written_by": "reglas", "diagnosis_id": 0,
    "audits": [{"at": "2026-12-01T10:00:00+00:00", "source": "auditoría #1", "text": f"{SECRET_WHO} · node.update · n", "proves": "x"}],
}  # fmt: skip


def test_a_stored_report_gives_audits_to_an_administrator_only(settings: Settings) -> None:
    async def make() -> int:
        eng = create_engine(settings, pool_size=1)
        async with create_session_factory(eng)() as db:
            alert = Alert(dedup_key="tw:sec01", source="rule", severity="info", title="tw sec01 sintética", state="active")  # fmt: skip
            db.add(alert)
            await db.flush()
            await service.log_event(db, "correlation", "Correlación de transporte: sintética", alert_id=alert.id, payload=STORED, author="diagnóstico")  # fmt: skip
            await db.commit()
            found = alert.id
        await eng.dispose()
        return found

    async def wipe(alert_id: int) -> None:
        eng = create_engine(settings, pool_size=1)
        async with create_session_factory(eng)() as db:
            await db.execute(delete(Alert).where(Alert.id == alert_id))
            await db.commit()
        await eng.dispose()

    alert_id = run(make())
    try:
        for role, sees in (
            (UserRole.VIEWER, False),
            (UserRole.OPERATOR, False),
            (UserRole.ADMIN, True),
        ):
            user = make_user(settings, role, tag="sec01")
            with client_for(settings, MODS) as client:
                login(client, user)
                page = client.get(f"/m/alerting/alert/{alert_id}")
                assert page.status_code == 200
                assert "Informe guardado antes" in page.text
                assert (SECRET_WHO in page.text) is sees, role
                assert ("Auditorías de las últimas 24 h" in page.text) is sees, role
                # the read API of alarms and traps never carries the report
                for path in ("/api/v1/alerts?view=all", "/api/v1/traps"):
                    assert SECRET_WHO not in client.get(path).text
    finally:
        run(wipe(alert_id))
