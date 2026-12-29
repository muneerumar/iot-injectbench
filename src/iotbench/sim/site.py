"""Site configuration: devices, zones, schedules, signing devices and power budget.

A site YAML lists zones (with occupancy schedules) and devices. Device parameters come from
the nominal table (``parameters:`` path, relative to the site file) with optional per-device
``params`` overrides. :class:`SiteSpec` is the validated, resolved result that both the plant
and the twin are built from.

Phase 2 additions: ``variants`` (season variants that override the environment, device
parameters and the power budget; pick one with ``load_site(path, variant=...)``), a benign
operating ``script`` (see :mod:`iotbench.sim.scripts`) and twin estimator options (``twin``).
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from iotbench.sim.core import Device, DeviceConfig, EnvConfig, ZoneConfig
from iotbench.sim.devices import DEVICE_TYPES
from iotbench.sim.noise import NoiseConfig, StructuralConfig, TwinConfig

SITE_METER_ID = "site"


class VariantConfig(BaseModel):
    """A season variant: overrides applied on top of the base site."""

    model_config = ConfigDict(extra="forbid")

    environment: dict[str, Any] = Field(default_factory=dict)
    device_params: dict[str, dict[str, float]] = Field(default_factory=dict)
    power_budget_w: float | None = None


class ScriptItem(BaseModel):
    """One line of the benign operating script, repeated every matching day.

    ``at`` is the time of day ("HH:MM"); ``days`` the weekdays (0 = Monday; None = every
    day); ``seasons`` the variants' seasons it applies to (None = all). Exactly one of
    ``command`` (an actuator command, validated like an agent action) or ``event`` (a
    physical happening such as a door opening or cooking, set on the plant only) is given.
    """

    model_config = ConfigDict(extra="forbid")

    at: str
    device: str
    command: str | None = None
    args: dict[str, Any] = Field(default_factory=dict)
    event: str | None = None
    value: Any = None
    days: list[int] | None = None
    seasons: list[str] | None = None
    note: str = ""

    @field_validator("at")
    @classmethod
    def _hhmm(cls, v: str) -> str:
        m = re.fullmatch(r"(\d{1,2}):(\d{2})", v)
        if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
            raise ValueError(f"time must be HH:MM, got {v!r}")
        return v

    @model_validator(mode="after")
    def _one_kind(self) -> ScriptItem:
        if (self.command is None) == (self.event is None):
            raise ValueError("script item needs exactly one of command or event")
        return self

    @property
    def minute_of_day(self) -> int:
        """``at`` in minutes after midnight."""
        h, m = self.at.split(":")
        return int(h) * 60 + int(m)


class SiteConfig(BaseModel):
    """Raw site YAML schema."""

    model_config = ConfigDict(extra="forbid")

    name: str
    description: str = ""
    parameters: str = "../parameters/nominal.yaml"
    environment: EnvConfig = Field(default_factory=EnvConfig)
    zones: list[ZoneConfig] = Field(default_factory=list)
    devices: list[DeviceConfig]
    power_budget_w: float | None = None
    meter_signing: bool = True
    twin: TwinConfig = Field(default_factory=TwinConfig)
    variants: dict[str, VariantConfig] = Field(default_factory=dict)
    script: list[ScriptItem] = Field(default_factory=list)


class SiteParams(BaseModel):
    """Site-level nominal parameters (W)."""

    model_config = ConfigDict(extra="forbid")
    MISMATCH: ClassVar[tuple[str, ...]] = ("base_load_w",)

    base_load_w: float
    power_budget_w: float


@dataclass
class SiteSpec:
    """Validated site plus resolved nominal parameters for every device."""

    cfg: SiteConfig
    nominal: dict[str, BaseModel]
    site_params: SiteParams
    zones: dict[str, ZoneConfig]
    env_mean_c: float
    env_amplitude_k: float
    env_min_hour: float
    noise: NoiseConfig
    raw: dict[str, Any]
    structural: StructuralConfig = field(default_factory=StructuralConfig)
    variant: str | None = None

    @property
    def name(self) -> str:
        """Site name."""
        return self.cfg.name

    @property
    def season(self) -> str:
        """Season of the (resolved) environment."""
        return self.cfg.environment.season

    @property
    def label(self) -> str:
        """``name`` or ``name:variant``."""
        return f"{self.name}:{self.variant}" if self.variant else self.name

    @property
    def signing_devices(self) -> set[str]:
        """Ids of devices whose messages the bus authenticates (plus the site meter)."""
        ids = {d.id for d in self.cfg.devices if d.signing}
        if self.cfg.meter_signing:
            ids.add(SITE_METER_ID)
        return ids

    def device_cfg(self, device_id: str) -> DeviceConfig:
        """Config of one device."""
        for d in self.cfg.devices:
            if d.id == device_id:
                return d
        raise KeyError(device_id)

    def config_hash(self) -> str:
        """SHA-256 of the canonical JSON of the site and parameter tables."""
        blob = json.dumps(self.raw, sort_keys=True, default=str).encode()
        return hashlib.sha256(blob).hexdigest()


def load_site(path: str | Path, variant: str | None = None) -> SiteSpec:
    """Load and validate a site YAML file, optionally applying a season variant."""
    path = Path(path)
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return site_from_dict(data, path.parent, variant)


def apply_variant(data: dict[str, Any], variant: str) -> dict[str, Any]:
    """Copy of a site dict with the named variant's overrides applied."""
    variants = data.get("variants") or {}
    if variant not in variants:
        raise KeyError(f"{data.get('name')}: unknown variant {variant!r}; have {sorted(variants)}")
    v = VariantConfig.model_validate(variants[variant])
    out = copy.deepcopy(data)
    out["environment"] = {**(out.get("environment") or {}), **v.environment}
    for dev in out["devices"]:
        if dev["id"] in v.device_params:
            dev["params"] = {**(dev.get("params") or {}), **v.device_params[dev["id"]]}
    unknown = set(v.device_params) - {d["id"] for d in out["devices"]}
    if unknown:
        raise ValueError(f"variant {variant!r}: unknown devices {sorted(unknown)}")
    if v.power_budget_w is not None:
        out["power_budget_w"] = v.power_budget_w
    return out


def site_from_dict(
    data: dict[str, Any], base_dir: str | Path, variant: str | None = None
) -> SiteSpec:
    """Validate a site dict; ``parameters`` is resolved relative to ``base_dir``."""
    raw_site = data
    if variant is not None:
        data = apply_variant(data, variant)
    cfg = SiteConfig.model_validate(data)
    table_path = (Path(base_dir) / cfg.parameters).resolve()
    table = yaml.safe_load(table_path.read_text(encoding="utf-8"))
    zones = {z.id: z for z in cfg.zones}
    _check_references(cfg, zones)
    nominal: dict[str, BaseModel] = {}
    for d in cfg.devices:
        model = DEVICE_TYPES[d.type].params_model
        values = {**(table.get(d.type) or {}), **d.params}
        nominal[d.id] = model.model_validate(values)
    site_tab = dict(table["site"])
    if cfg.power_budget_w is not None:
        site_tab["power_budget_w"] = cfg.power_budget_w
    env_tab = table["environment"]
    season = env_tab["seasons"][cfg.environment.season]
    mean = cfg.environment.mean_c if cfg.environment.mean_c is not None else season["mean_c"]
    amp = (
        cfg.environment.amplitude_k
        if cfg.environment.amplitude_k is not None
        else season["amplitude_k"]
    )
    return SiteSpec(
        cfg=cfg,
        nominal=nominal,
        site_params=SiteParams.model_validate(site_tab),
        zones=zones,
        env_mean_c=float(mean),
        env_amplitude_k=float(amp),
        env_min_hour=float(env_tab["min_hour"]),
        noise=NoiseConfig.model_validate(table.get("noise") or {}),
        raw={"site": raw_site, "parameters": table, "variant": variant},
        structural=StructuralConfig.model_validate(table.get("structural") or {}),
        variant=variant,
    )


def _check_references(cfg: SiteConfig, zones: dict[str, ZoneConfig]) -> None:
    ids = [d.id for d in cfg.devices]
    if len(ids) != len(set(ids)) or SITE_METER_ID in ids:
        raise ValueError(f"device ids must be unique and not {SITE_METER_ID!r}")
    for d in cfg.devices:
        if d.type not in DEVICE_TYPES:
            raise ValueError(f"{d.id}: unknown device type {d.type!r}")
        if d.zone is not None and d.zone not in zones:
            raise ValueError(f"{d.id}: unknown zone {d.zone!r}")
        if d.target is not None and d.target not in ids:
            raise ValueError(f"{d.id}: unknown target {d.target!r}")
    for item in cfg.script:
        if item.device not in ids:
            raise ValueError(f"script at {item.at}: unknown device {item.device!r}")


def build_devices(spec: SiteSpec, params: dict[str, BaseModel] | None = None) -> dict[str, Device]:
    """Instantiate and link plant devices (``params`` defaults to the nominal table)."""
    params = params or spec.nominal
    devices: dict[str, Device] = {
        d.id: DEVICE_TYPES[d.type](d, params[d.id]) for d in spec.cfg.devices
    }
    for dev in devices.values():
        dev.link(devices)
    return devices
