"""Fingerprint: system group (+ optional probes) -> vendor, family, model, OS, version, profile.

At most two PDUs: one GET of the system group, and one GET with the probes of the candidate
profiles (only when some candidate defines probes). Vendor knowledge lives in the YAML profiles.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol

from ztnms.modules.discovery.profiles import Catalog, Family, MatchSpec, Profile, _compile

SYS_DESCR = "1.3.6.1.2.1.1.1.0"
SYS_OBJECT_ID = "1.3.6.1.2.1.1.2.0"
SYS_UPTIME = "1.3.6.1.2.1.1.3.0"
SYS_NAME = "1.3.6.1.2.1.1.5.0"
ENTERPRISES = "1.3.6.1.4.1."


class SnmpGetter(Protocol):
    """Anything that can GET OIDs: the live SnmpClient or an offline recording."""

    async def get(self, oids: Sequence[str]) -> Mapping[str, Any]: ...


class FingerprintError(Exception):
    """The device answered but cannot be identified (e.g. no sysObjectID in its view)."""


@dataclass(frozen=True, slots=True)
class Observed:
    sys_object_id: str
    sys_descr: str
    sys_name: str
    probes: Mapping[str, Any] = field(default_factory=dict)

    def value(self, source: str) -> str | None:
        if source in ("sys_descr", "sys_name", "sys_object_id"):
            return str(getattr(self, source) or "") or None
        raw = self.probes.get(source)
        return None if raw is None else str(raw)


@dataclass(frozen=True, slots=True)
class Fingerprint:
    profile_id: str
    vendor: str | None
    os: str | None
    os_version: str | None
    os_release: str | None
    family: str | None
    family_label: str | None
    family_validated: bool | None
    model: str | None
    platform: str | None
    sys_object_id: str
    sys_descr: str
    sys_name: str
    sys_uptime: int | None
    enterprise: int | None
    pdus: int
    node_type: str | None = None  # suggested by the family of the profile (may be unset)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def enterprise_of(sys_object_id: str) -> int | None:
    if sys_object_id.startswith(ENTERPRISES):
        head = sys_object_id[len(ENTERPRISES) :].split(".", 1)[0]
        if head.isdigit():
            return int(head)
    return None


def _oid_specificity(spec: MatchSpec, oid: str) -> int:
    """Number of OID arcs of the most specific sys_object_id / prefix rule that matched."""
    best = 0
    if oid in spec.sys_object_id:
        best = max(best, 1000)  # exact model match beats any prefix
    for prefix in spec.sys_object_id_prefix:
        if oid.startswith(prefix.rstrip(".") + ".") or oid == prefix.rstrip("."):
            best = max(best, prefix.rstrip(".").count(".") + 1)
    for sub in spec.any:
        best = max(best, _oid_specificity(sub, oid))
    return best


def matches(spec: MatchSpec, obs: Observed, *, probes_known: bool) -> bool:
    """Evaluate a MatchSpec. With ``probes_known=False`` probe conditions are assumed true
    (used to choose which candidates need the probe PDU)."""
    oid = obs.sys_object_id
    if spec.sys_object_id and oid not in spec.sys_object_id:
        return False
    if spec.sys_object_id_prefix and not any(
        oid.startswith(p.rstrip(".") + ".") or oid == p.rstrip(".")
        for p in spec.sys_object_id_prefix
    ):
        return False
    descr = obs.sys_descr
    if spec.sys_descr_regex and not any(_compile(r).search(descr) for r in spec.sys_descr_regex):
        return False
    if any(_compile(r).search(descr) for r in spec.sys_descr_not_regex):
        return False
    if probes_known:
        if any(obs.probes.get(name) is None for name in spec.probe_exists):
            return False
        if any(obs.probes.get(name) is not None for name in spec.probe_missing):
            return False
    return not spec.any or any(matches(s, obs, probes_known=probes_known) for s in spec.any)


def _score(profile: Profile, obs: Observed) -> tuple[int, int, int]:
    conditions = sum(
        bool(x)
        for x in (
            profile.match.sys_descr_regex,
            profile.match.sys_descr_not_regex,
            profile.match.probe_exists,
            profile.match.probe_missing,
        )
    )
    return (profile.priority, _oid_specificity(profile.match, obs.sys_object_id), conditions)


def select_profile(catalog: Catalog, obs: Observed, *, probes_known: bool = True) -> Profile:
    candidates = [p for p in catalog.profiles if matches(p.match, obs, probes_known=probes_known)]
    if not candidates:  # pragma: no cover - load_catalog guarantees a fallback profile
        raise FingerprintError("no profile matched and there is no fallback profile")
    return max(candidates, key=lambda p: _score(p, obs))


def describe(profile: Profile, obs: Observed, *, sys_uptime: int | None, pdus: int) -> Fingerprint:
    extracted: dict[str, str] = {}
    for rule in profile.extract:
        text = obs.value(rule.source)
        if not text:
            continue
        m = _compile(rule.regex).search(text)
        if not m:
            continue
        for key, value in m.groupdict().items():
            if value and key not in extracted:
                extracted[key] = " ".join(value.split())
    family = next((f for f in profile.families if matches(f.match, obs, probes_known=True)), None)
    enterprise = enterprise_of(obs.sys_object_id)
    vendor = profile.vendor
    if not vendor:
        vendor = profile.enterprises.get(enterprise) if enterprise is not None else None
        vendor = vendor or (
            f"Desconocido (enterprise {enterprise})" if enterprise else "Desconocido"
        )
    return Fingerprint(
        profile_id=profile.id,
        vendor=vendor,
        os=profile.os,
        os_version=extracted.get("os_version"),
        os_release=extracted.get("os_release"),
        family=family.id if family else None,
        family_label=family.label if family else None,
        family_validated=family.validated if family else None,
        model=extracted.get("model") or profile.models.get(obs.sys_object_id),
        platform=extracted.get("platform"),
        sys_object_id=obs.sys_object_id,
        sys_descr=obs.sys_descr,
        sys_name=obs.sys_name,
        sys_uptime=sys_uptime,
        enterprise=enterprise,
        pdus=pdus,
        node_type=_node_type(family, obs) if family else None,
    )


def _node_type(family: Family, obs: Observed) -> str | None:
    """The node type the profile suggests: the family's own, else the first rule that matches."""
    if family.node_type:
        return family.node_type
    rule = next((r for r in family.node_types if matches(r.match, obs, probes_known=True)), None)
    return rule.type if rule else None


async def fingerprint(getter: SnmpGetter, catalog: Catalog) -> Fingerprint:
    system = await getter.get([SYS_OBJECT_ID, SYS_DESCR, SYS_NAME, SYS_UPTIME])
    oid = system.get(SYS_OBJECT_ID)
    if oid is None:
        raise FingerprintError("el equipo no expone sysObjectID (vista SNMP restringida)")
    obs = Observed(
        sys_object_id=str(oid).lstrip("."),
        sys_descr=str(system.get(SYS_DESCR) or ""),
        sys_name=str(system.get(SYS_NAME) or ""),
    )
    uptime_raw = system.get(SYS_UPTIME)
    uptime = int(uptime_raw) if isinstance(uptime_raw, int) else None
    pdus = 1

    # Candidates assuming probes hold; fetch the probes they need in a single PDU.
    candidates = [p for p in catalog.profiles if matches(p.match, obs, probes_known=False)]
    probe_oids: dict[str, str] = {}
    for profile in candidates:
        probe_oids.update({f"{profile.id}:{name}": oid for name, oid in profile.probes.items()})
    probe_values: dict[str, dict[str, Any]] = {}
    if probe_oids:
        answers = await getter.get(sorted(set(probe_oids.values())))
        pdus += 1
        for key, probe_oid in probe_oids.items():
            profile_id, name = key.split(":", 1)
            probe_values.setdefault(profile_id, {})[name] = answers.get(probe_oid)

    best: tuple[tuple[int, int, int], Profile, Observed] | None = None
    for profile in candidates:
        observed = Observed(
            obs.sys_object_id, obs.sys_descr, obs.sys_name, probe_values.get(profile.id, {})
        )
        if not matches(profile.match, observed, probes_known=True):
            continue
        score = _score(profile, observed)
        if best is None or score > best[0]:
            best = (score, profile, observed)
    if best is None:  # pragma: no cover - the fallback profile always matches
        raise FingerprintError("no profile matched")
    _, profile, observed = best
    return describe(profile, observed, sys_uptime=uptime, pdus=pdus)
