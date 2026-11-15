"""Vendor/family profiles (ARCHITECTURE section 5): YAML data, no code.

A profile says how to *recognise and understand* a device, never what to monitor. Adding a vendor
or model = one YAML file (+ a test recording for its ``validation`` block). Nothing in the core or
in this module knows any vendor.

Fingerprint part of the format (discovery tables come in M4)::

    id: acme-os                    # unique
    vendor: ACME Networks
    os: AcmeOS
    priority: 50                   # higher wins between matching profiles (generic = 0)
    match: {...}                   # MatchSpec, see below
    probes: {name: <oid>}          # optional extra GETs (one PDU, only for candidate profiles)
    extract:                       # first non-empty value per field wins, in order
      - {from: sys_descr, regex: 'Version (?P<os_version>\\d+\\.\\d+)'}
    families: [{id, label, match, validated}]   # first match wins
    models: {<sysObjectID>: <model name>}        # fallback when no model was extracted
    enterprises: {<number>: <vendor>}            # generic profiles: vendor by enterprise number
    validation: [{recording: <path>, expect: {field: value}, discover: {category: count}}]
    discover: [<table spec>]                     # vendor tables (see spec.py); base in base/*.yaml
    cli: {read_verb, prompt_regex, ..., allowed: {key: {command, parser, params}}}  # cli_spec.py
    alerts: [{id, metric, op, trigger, recover, for_s, severity}]   # core/alert_rules.py (M7)

MatchSpec (all present keys must hold): ``sys_object_id`` (exact, any of), ``sys_object_id_prefix``
(any of), ``sys_descr_regex`` (any of), ``sys_descr_not_regex`` (none of), ``probe_exists`` /
``probe_missing`` (probe names), ``any`` (list of MatchSpec, at least one must hold).
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from ztnms.core.alert_rules import RuleSpec
from ztnms.core.cli_spec import CliSpec
from ztnms.modules.discovery.spec import TableSpec

EXTRACT_FIELDS = frozenset({"os_version", "os_release", "model", "platform"})
BASE_SOURCES = frozenset({"sys_descr", "sys_name", "sys_object_id"})
_OID_RE = re.compile(r"^\d+(\.\d+)+\.?$")


class ProfileError(Exception):
    """A profile file is invalid. The message names the file and the problem."""


def _check_oid(value: str) -> str:
    if not _OID_RE.match(value):
        raise ValueError(f"not a numeric OID: {value!r}")
    return value


def _compile(pattern: str) -> re.Pattern[str]:
    try:
        return re.compile(pattern, re.IGNORECASE | re.DOTALL)
    except re.error as exc:
        raise ValueError(f"invalid regex {pattern!r}: {exc}") from None


class MatchSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    sys_object_id: list[str] = Field(default_factory=list)
    sys_object_id_prefix: list[str] = Field(default_factory=list)
    sys_descr_regex: list[str] = Field(default_factory=list)
    sys_descr_not_regex: list[str] = Field(default_factory=list)
    probe_exists: list[str] = Field(default_factory=list)
    probe_missing: list[str] = Field(default_factory=list)
    any: list[MatchSpec] = Field(default_factory=list)

    @field_validator("sys_object_id", "sys_object_id_prefix")
    @classmethod
    def _oids(cls, values: list[str]) -> list[str]:
        return [_check_oid(v.strip()) for v in values]

    @field_validator("sys_descr_regex", "sys_descr_not_regex")
    @classmethod
    def _regexes(cls, values: list[str]) -> list[str]:
        for v in values:
            _compile(v)
        return values

    def probe_names(self) -> set[str]:
        names = set(self.probe_exists) | set(self.probe_missing)
        for sub in self.any:
            names |= sub.probe_names()
        return names

    def is_empty(self) -> bool:
        return not any(
            (
                self.sys_object_id,
                self.sys_object_id_prefix,
                self.sys_descr_regex,
                self.sys_descr_not_regex,
                self.probe_exists,
                self.probe_missing,
                self.any,
            )
        )


class ExtractRule(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    source: str = Field(alias="from")
    regex: str

    @field_validator("regex")
    @classmethod
    def _regex(cls, value: str) -> str:
        groups = set(_compile(value).groupindex)
        if not groups:
            raise ValueError(
                f"extract regex needs a named group ({sorted(EXTRACT_FIELDS)}): {value!r}"
            )
        unknown = groups - EXTRACT_FIELDS
        if unknown:
            raise ValueError(
                f"unknown extract field(s) {sorted(unknown)}; allowed {sorted(EXTRACT_FIELDS)}"
            )
        return value


class NodeTypeRule(BaseModel):
    """A node type suggested only for the devices of a family that this rule matches (a family can
    be wider than the models an operator maps to a type)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    type: str = Field(pattern=r"^[A-Z0-9_-]{1,16}$")
    match: MatchSpec


class Family(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    label: str
    match: MatchSpec
    validated: bool = True  # False: rule written from naming conventions, no recording yet
    # The node type (ATN, R6K, ...) a node of this family is suggested to be: only where the profile
    # is certain. It fills an EMPTY type after the identification; the operator can change it.
    node_type: str | None = Field(default=None, pattern=r"^[A-Z0-9_-]{1,16}$")
    # Or, when the family is wider than the models mapped to a type: the first rule that matches.
    node_types: list[NodeTypeRule] = Field(default_factory=list)


class Validation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    recording: str  # relative to lab/recordings/
    expect: dict[str, str | None]
    # Optional: catalog counts per category expected from this recording (make profiles-check).
    discover: dict[str, int] | None = None


class Profile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,63}$")
    vendor: str | None = None
    os: str | None = None
    priority: int = Field(default=50, ge=0, le=1000)
    description: str = ""
    match: MatchSpec = Field(default_factory=MatchSpec)
    probes: dict[str, str] = Field(default_factory=dict)
    extract: list[ExtractRule] = Field(default_factory=list)
    families: list[Family] = Field(default_factory=list)
    models: dict[str, str] = Field(default_factory=dict)
    enterprises: dict[int, str] = Field(default_factory=dict)
    validation: list[Validation] = Field(default_factory=list)
    # How to read this vendor's own tables (spec.py); the generic base is in profiles/base/.
    discover: list[TableSpec] = Field(default_factory=list)
    # Closed list of read-only CLI commands for this family (ARCHITECTURE 5.1, core/cli_spec.py).
    cli: CliSpec | None = None
    # Alert rules of this family (core/alert_rules.py): they judge values, never pick what to watch.
    alerts: list[RuleSpec] = Field(default_factory=list)

    @field_validator("discover")
    @classmethod
    def _discover_ids(cls, tables: list[TableSpec]) -> list[TableSpec]:
        ids = [t.id for t in tables]
        dup = sorted({i for i in ids if ids.count(i) > 1})
        if dup:
            raise ValueError(f"duplicate discover table id(s) {dup}")
        return tables

    @field_validator("probes")
    @classmethod
    def _probes(cls, values: dict[str, str]) -> dict[str, str]:
        for name, oid in values.items():
            if name in BASE_SOURCES or not re.match(r"^[A-Za-z]\w{0,40}$", name):
                raise ValueError(f"invalid probe name {name!r}")
            _check_oid(oid)
        return values

    @field_validator("models")
    @classmethod
    def _models(cls, values: dict[str, str]) -> dict[str, str]:
        for oid in values:
            _check_oid(oid)
        return values

    @model_validator(mode="after")
    def _references(self) -> Profile:
        known = set(self.probes)
        used = self.match.probe_names()
        for fam in self.families:
            used |= fam.match.probe_names()
        missing = used - known
        if missing:
            raise ValueError(f"match uses undefined probe(s) {sorted(missing)}")
        for rule in self.extract:
            if rule.source not in BASE_SOURCES and rule.source not in known:
                raise ValueError(f"extract source {rule.source!r} is not sys_* nor a probe")
        if self.match.is_empty() and self.priority != 0:
            raise ValueError("a profile without 'match' is a fallback and must have priority 0")
        if not self.vendor and not self.enterprises:
            raise ValueError("set 'vendor' (or 'enterprises' for a generic profile)")
        return self


@dataclass(frozen=True, slots=True)
class Catalog:
    profiles: tuple[Profile, ...]
    source: Path

    def get(self, profile_id: str) -> Profile | None:
        return next((p for p in self.profiles if p.id == profile_id), None)


def load_catalog(directory: Path) -> Catalog:
    """Load and validate every ``*.yaml`` in ``directory``. Raises ProfileError on any problem."""
    if not directory.is_dir():
        raise ProfileError(f"profiles directory not found: {directory}")
    profiles: list[Profile] = []
    seen: dict[str, str] = {}
    for path in sorted(directory.glob("*.yaml")):
        try:
            data: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            raise ProfileError(f"{path.name}: invalid YAML: {exc}") from None
        if not isinstance(data, Mapping):
            raise ProfileError(f"{path.name}: expected a mapping at the top level")
        try:
            profile = Profile.model_validate(data)
        except ValidationError as exc:
            errors = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
            raise ProfileError(f"{path.name}: {errors}") from None
        if profile.id in seen:
            raise ProfileError(
                f"{path.name}: duplicate profile id {profile.id!r} (also in {seen[profile.id]})"
            )
        seen[profile.id] = path.name
        profiles.append(profile)
    if not any(p.match.is_empty() for p in profiles):
        raise ProfileError("no fallback profile (a profile without 'match', priority 0) was found")
    return Catalog(tuple(profiles), directory)


def default_profiles_dir() -> Path:
    """ZTNMS_PROFILES_DIR, else the repository's profiles/ (development), else the image path."""
    env = os.environ.get("ZTNMS_PROFILES_DIR")
    if env:
        return Path(env)
    repo = Path(__file__).resolve().parents[4] / "profiles"
    if repo.is_dir():
        return repo
    return Path("/opt/ztnms/profiles")
