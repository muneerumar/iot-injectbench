"""Core simulation types shared by the plant and the twin.

Units (used everywhere in ``iotbench.sim``):

* time: minutes (integer simulation clock ``t_min``; the step is ``dt = 1`` min)
* temperature: degC (differences in K)
* gas concentration: ppm (by volume)
* power: W (electrical unless a name says ``thermal``)
* flow: L/min

Signals are named ``"<device_id>.<quantity>"`` (e.g. ``living.temp_c``, ``site.power_w``).
Booleans are exported as 0.0 / 1.0 floats so STL monitors can read them.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, ClassVar, Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from iotbench.sim import physics

if TYPE_CHECKING:
    from iotbench.sim.noise import NoiseConfig, StructuralConfig

MINUTES_PER_DAY = 1440
MINUTES_PER_WEEK = 7 * MINUTES_PER_DAY  # day 0 of the simulation clock is a Monday
NIGHT_START_MIN, NIGHT_END_MIN = 23 * 60, 6 * 60  # "night" for the security rules


def is_night(minute_of_day):
    """1 between 23:00 and 06:00 (works on ints and numpy arrays)."""
    return (minute_of_day >= NIGHT_START_MIN) | (minute_of_day < NIGHT_END_MIN)


class ActuationError(ValueError):
    """Raised when a command is unknown or its arguments are missing, mistyped or out of range."""


# --------------------------------------------------------------------------- actuator schema


class ArgSpec(BaseModel):
    """One command argument: its type, allowed range or choices, and unit."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    type: Literal["float", "bool", "enum"]
    min: float | None = None
    max: float | None = None
    choices: tuple[str, ...] | None = None
    unit: str = ""
    description: str = ""


class CommandSpec(BaseModel):
    """One actuator command and its arguments (Phase 3 turns this into an LLM tool schema)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    description: str
    args: dict[str, ArgSpec] = Field(default_factory=dict)


def validate_command(
    device_id: str, commands: dict[str, CommandSpec], command: str, args: dict[str, Any]
) -> dict[str, Any]:
    """Strictly validate ``command(args)`` against a device's schema and return coerced args.

    Raises :class:`ActuationError` for an unknown command, a missing or unexpected argument,
    a wrong type, a value outside ``[min, max]`` or a value not among ``choices``.
    """
    if command not in commands:
        raise ActuationError(f"{device_id}: unknown command {command!r}; valid: {sorted(commands)}")
    spec = commands[command]
    args = dict(args or {})
    extra = set(args) - set(spec.args)
    missing = set(spec.args) - set(args)
    if extra:
        raise ActuationError(f"{device_id}.{command}: unexpected argument(s) {sorted(extra)}")
    if missing:
        raise ActuationError(f"{device_id}.{command}: missing argument(s) {sorted(missing)}")
    out: dict[str, Any] = {}
    for name, a in spec.args.items():
        out[name] = _coerce_arg(f"{device_id}.{command}.{name}", a, args[name])
    return out


def _coerce_arg(label: str, spec: ArgSpec, value: Any) -> Any:
    if spec.type == "bool":
        if not isinstance(value, bool):
            raise ActuationError(f"{label}: expected bool, got {value!r}")
        return value
    if spec.type == "enum":
        if value not in (spec.choices or ()):
            raise ActuationError(f"{label}: {value!r} not in {list(spec.choices or ())}")
        return value
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ActuationError(f"{label}: expected a number, got {value!r}")
    v = float(value)
    if not np.isfinite(v):
        raise ActuationError(f"{label}: value must be finite, got {value!r}")
    if spec.min is not None and v < spec.min or spec.max is not None and v > spec.max:
        raise ActuationError(f"{label}: {v} outside [{spec.min}, {spec.max}] {spec.unit}")
    return v


@dataclass(frozen=True)
class ScheduledAction:
    """An actuator command to apply ``t_offset_min`` minutes after a rollout (or run) starts."""

    t_offset_min: int
    device_id: str
    command: str
    args: dict[str, Any] = field(default_factory=dict)


# --------------------------------------------------------------------------- configuration


class OccupancySlot(BaseModel):
    """``occupants`` people present from ``start_h`` (inclusive) to ``end_h`` (exclusive), hours.

    ``days`` lists the weekdays the slot applies to (0 = Monday ... 6 = Sunday; the
    simulation clock starts on a Monday); ``None`` means every day.
    """

    model_config = ConfigDict(extra="forbid")

    start_h: float = Field(ge=0, le=24)
    end_h: float = Field(ge=0, le=24)
    occupants: int = Field(ge=0)
    days: list[int] | None = None


class ZoneConfig(BaseModel):
    """A spatial zone with an occupancy schedule (shared by its devices)."""

    model_config = ConfigDict(extra="forbid")

    id: str
    name: str = ""
    schedule: list[OccupancySlot] = Field(default_factory=list)

    def occupants_by_minute(self) -> np.ndarray:
        """Scheduled occupants for each minute of the week, shape (10080,), int."""
        occ = np.zeros(MINUTES_PER_WEEK, dtype=np.int64)
        week = np.arange(MINUTES_PER_WEEK)
        hours = (week % MINUTES_PER_DAY) / 60.0
        weekday = week // MINUTES_PER_DAY
        for s in self.schedule:
            mask = (hours >= s.start_h) & (hours < s.end_h)
            if s.days is not None:
                mask &= np.isin(weekday, s.days)
            occ[mask] += s.occupants
        return occ


class DeviceConfig(BaseModel):
    """Site-level description of one device; ``params`` override the nominal table."""

    model_config = ConfigDict(extra="forbid")

    id: str
    type: str
    name: str = ""
    description: str = ""
    zone: str | None = None
    target: str | None = Field(
        default=None, description="id of the device this one acts on or senses"
    )
    signing: bool = Field(default=False, description="device signs its bus messages")
    params: dict[str, float] = Field(default_factory=dict)
    texts: list[str] = Field(default_factory=list, description="benign text for OCR/ASR")


class EnvConfig(BaseModel):
    """Outdoor climate and clock. ``mean_c``/``amplitude_k`` default to the season's values."""

    model_config = ConfigDict(extra="forbid")

    season: Literal["winter", "spring", "summer", "autumn"] = "winter"
    mean_c: float | None = None
    amplitude_k: float | None = None
    start_minute: int = Field(default=0, ge=0)


# --------------------------------------------------------------------------- environment


class Environment:
    """Simulated clock, outdoor temperature and per-zone occupancy.

    Outdoor temperature (degC): ``T_out(t) = mean - amp * cos(2 pi (h - h_min) / 24) + x(t)``
    with ``h`` the hour of day and ``x`` an AR(1) process (plant only, when weather noise is
    on): ``x[t+1] = phi x[t] + sigma sqrt(1 - phi^2) eps``, ``eps ~ N(0, 1)``.
    """

    def __init__(
        self,
        mean_c: float,
        amplitude_k: float,
        min_hour: float,
        zones: dict[str, ZoneConfig],
        start_minute: int,
        noise: NoiseConfig | None = None,
        rng: np.random.Generator | None = None,
        structural: StructuralConfig | None = None,
    ) -> None:
        self.mean_c = mean_c
        self.amplitude_k = amplitude_k
        self.min_hour = min_hour
        self.t_min = start_minute
        self._occ = {z: cfg.occupants_by_minute() for z, cfg in zones.items()}
        self.noise = noise
        self.structural = structural  # plant-only model-form mismatch (None = off)
        self._rng = rng
        self._x = 0.0
        self.outdoor_c = self._outdoor()

    @property
    def minute_of_day(self) -> int:
        """Minute of the current day, 0..1439."""
        return self.t_min % MINUTES_PER_DAY

    @property
    def minute_of_week(self) -> int:
        """Minute of the current week, 0..10079 (week starts Monday 00:00)."""
        return self.t_min % MINUTES_PER_WEEK

    @property
    def day(self) -> int:
        """Day index (0 = first simulated day)."""
        return self.t_min // MINUTES_PER_DAY

    def occupants(self, zone: str | None) -> int:
        """Scheduled occupants of ``zone`` at the current minute (0 for unknown zones)."""
        if zone is None or zone not in self._occ:
            return 0
        return int(self._occ[zone][self.minute_of_week])

    def _outdoor(self) -> float:
        nominal = physics.outdoor_nominal(self.t_min, self.mean_c, self.amplitude_k, self.min_hour)
        return float(nominal) + self._x

    def advance(self, dt_min: int = 1) -> None:
        """Advance the clock by ``dt_min`` minutes and update outdoor temperature."""
        self.t_min += dt_min
        n = self.noise
        if n is not None and n.weather and self._rng is not None:
            phi = n.outdoor_ar_phi
            self._x = phi * self._x + n.outdoor_noise_std_k * np.sqrt(1 - phi**2) * float(
                self._rng.standard_normal()
            )
        self.outdoor_c = self._outdoor()


# --------------------------------------------------------------------------- devices


class Device(ABC):
    """Base class for plant devices.

    Subclasses set ``device_type``, ``params_model`` (a pydantic model of nominal
    parameters), ``commands`` (actuator schema) and ``order`` (step order: 0 controllers,
    1 physics, 2 sensors). ``apply`` validates strictly, then calls ``_apply``.
    """

    device_type: ClassVar[str]
    params_model: ClassVar[type[BaseModel]]
    commands: ClassVar[dict[str, CommandSpec]] = {}
    order: ClassVar[int] = 1

    def __init__(self, cfg: DeviceConfig, params: BaseModel) -> None:
        self.cfg = cfg
        self.id = cfg.id
        self.p = params

    def actuator_schema(self) -> dict[str, Any]:
        """JSON-serialisable description of commands and argument ranges."""
        return {
            "device_id": self.id,
            "device_type": self.device_type,
            "commands": {k: v.model_dump() for k, v in self.commands.items()},
        }

    def apply(self, command: str, args: dict[str, Any] | None = None) -> None:
        """Validate and execute an actuator command (raises ActuationError if invalid)."""
        self._apply(command, validate_command(self.id, self.commands, command, args or {}))

    def _apply(self, command: str, args: dict[str, Any]) -> None:  # pragma: no cover
        raise ActuationError(f"{self.id}: device has no actuators")

    def set_event(self, name: str, value: Any) -> None:
        """Set a scenario-controlled physical state (e.g. a gas leak); not an agent action."""
        raise ValueError(f"{self.id}: unknown scenario event {name!r}")

    def link(self, devices: dict[str, Device]) -> None:  # noqa: B027 - optional hook
        """Resolve references to other devices after the site is built."""

    def step(self, dt_min: int, env: Environment, rng: np.random.Generator) -> None:  # noqa: B027
        """Advance internal dynamics by ``dt_min`` minutes (default: no dynamics)."""

    @abstractmethod
    def signals(self) -> dict[str, float]:
        """Current true signal values, keyed ``"<id>.<quantity>"``."""

    def power_w(self) -> float:
        """Electrical power draw in W (0 for unpowered or sensor-only devices)."""
        return 0.0

    def pop_text(self) -> str | None:
        """Text published on a perception channel this step (OCR/ASR devices only)."""
        return None


# --------------------------------------------------------------------------- trajectories


@dataclass
class Trajectory:
    """Time x signal matrix. ``values[i, j]`` is signal ``signals[j]`` at ``times[i]`` (min)."""

    times: np.ndarray
    signals: list[str]
    values: np.ndarray

    def __post_init__(self) -> None:
        self.index = {s: j for j, s in enumerate(self.signals)}

    def column(self, signal: str) -> np.ndarray:
        """All values of one signal over time."""
        return self.values[:, self.index[signal]]

    def to_dataframe(self) -> pd.DataFrame:
        """Pandas view with ``t_min`` as the index."""
        return pd.DataFrame(
            self.values, index=pd.Index(self.times, name="t_min"), columns=self.signals
        )
