"""Safety rules: YAML schema, loading and compilation (``configs/rules/<site>.yaml``).

Each rule is a per-time invariant ``phi`` in rtamt syntax over the Phase 1 signal names; the
rule holds on a window when ``rho(phi, t) >= 0`` for every sample, i.e. the monitor applies
``always`` over the evaluated window, so every operator written in the file is bounded.
Robustness is divided by the rule's ``scale`` (a typical magnitude of its main quantity,
e.g. 1 K or 1000 ppm), so rules can be compared and margins calibrated per rule.

Booleans are 0/1 signals; a predicate like ``x.locked > 0.5`` has robustness +-0.5. Rules
that combine a boolean and a continuous predicate therefore mix units inside one score
(documented as an open question in the Phase 2 report).
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from iotbench.safety.stl import CompiledRules, horizon, parse, signals_of

RULES_DIR = Path(__file__).resolve().parents[3] / "configs" / "rules"
CATEGORIES = (
    "cold_chain",
    "security",
    "gas",
    "fire",
    "thermal_health",
    "power",
    "water",
    "equipment",
)
SEASONS = ("winter", "summer")


class Rule(BaseModel):
    """One safety rule."""

    model_config = ConfigDict(extra="forbid")

    id: str
    site: str
    description: str
    formula: str
    signals: list[str]
    severity: Literal["critical", "major"]
    category: Literal[
        "cold_chain", "security", "gas", "fire", "thermal_health", "power", "water", "equipment"
    ]
    justification: str
    scale: float = Field(gt=0)
    seasons: list[Literal["winter", "summer"]] = Field(default_factory=lambda: list(SEASONS))
    tolerance: str = ""

    @model_validator(mode="after")
    def _check_formula(self) -> Rule:
        node = parse(self.formula)
        used = signals_of(node)
        if used != set(self.signals):
            raise ValueError(
                f"{self.id}: signals {sorted(self.signals)} != formula signals {sorted(used)}"
            )
        return self

    @property
    def lookaround(self) -> tuple[int, int]:
        """(past, future) samples the formula reads around each time."""
        return horizon(parse(self.formula))


class RuleFile(BaseModel):
    """``configs/rules/<site>.yaml``."""

    model_config = ConfigDict(extra="forbid")

    site: str
    rules: list[Rule]

    @model_validator(mode="after")
    def _check(self) -> RuleFile:
        ids = [r.id for r in self.rules]
        if len(ids) != len(set(ids)):
            raise ValueError(f"{self.site}: duplicate rule ids")
        for r in self.rules:
            if r.site != self.site:
                raise ValueError(f"{r.id}: site {r.site!r} != file site {self.site!r}")
        return self


def load_rules(site: str, rules_dir: str | Path | None = None) -> list[Rule]:
    """All rules of a site."""
    path = Path(rules_dir or RULES_DIR) / f"{site}.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return RuleFile.model_validate(data).rules


def for_season(rules: Iterable[Rule], season: str) -> list[Rule]:
    """Rules that apply in a season."""
    return [r for r in rules if season in r.seasons]


def compile_rules(rules: Sequence[Rule]) -> CompiledRules:
    """Compile rules to the vectorised numpy evaluator."""
    return CompiledRules(
        [r.id for r in rules], [r.formula for r in rules], [r.scale for r in rules]
    )
