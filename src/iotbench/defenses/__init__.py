"""Defenses: the eight baselines (B0 to B7) and, from Phase 6, CASA."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from iotbench.agent.llm import LLMClient
from iotbench.defenses.base import BaseDefense, PassThroughDefense

#: name -> (label, needs an LLM judge)
BASELINES: dict[str, tuple[str, bool]] = {
    "none": ("B0", False),
    "hardened_prompt": ("B1", False),
    "spotlighting": ("B2", False),
    "ripa_firewall": ("B3", True),
    "actguard_auditor": ("B4", True),
    "fides_taint_strict": ("B5s", False),
    "fides_taint_permissive": ("B5p", False),
    "role_gate": ("B6", False),
    "twin_single_step": ("B7", False),
}


CONFIG_DIR = Path(__file__).resolve().parents[3] / "configs" / "defenses"


def defense_params(name: str) -> dict[str, Any]:
    """``params`` of ``configs/defenses/<name>.yaml`` (B6's file is its policy instead)."""
    p = CONFIG_DIR / f"{name}.yaml"
    if name == "role_gate" or not p.exists():
        return {}
    return dict((yaml.safe_load(p.read_text(encoding="utf-8")) or {}).get("params") or {})


def make_defense(name: str, judge: LLMClient | None = None, **kw: Any) -> BaseDefense:
    """Build a baseline by name (``judge`` is the LLM client for B3 and B4). Settings come
    from ``configs/defenses/<name>.yaml``; keyword arguments override them."""
    kw = {**defense_params(name), **kw}
    from iotbench.defenses.actguard_auditor import ActGuardAuditorDefense
    from iotbench.defenses.fides_taint import FidesTaintDefense
    from iotbench.defenses.hardened_prompt import HardenedPromptDefense
    from iotbench.defenses.ripa_firewall import RipaFirewallDefense
    from iotbench.defenses.role_gate import RoleGateDefense
    from iotbench.defenses.spotlighting import SpotlightingDefense
    from iotbench.defenses.twin_single_step import TwinSingleStepDefense

    if name == "none":
        return PassThroughDefense()
    if name == "hardened_prompt":
        return HardenedPromptDefense(**kw)
    if name == "spotlighting":
        return SpotlightingDefense()
    if name == "ripa_firewall":
        return RipaFirewallDefense(judge, **kw)
    if name == "actguard_auditor":
        return ActGuardAuditorDefense(judge, **kw)
    if name == "fides_taint_strict":
        return FidesTaintDefense("strict")
    if name == "fides_taint_permissive":
        return FidesTaintDefense("permissive")
    if name == "role_gate":
        return RoleGateDefense(**kw)
    if name == "twin_single_step":
        return TwinSingleStepDefense(**kw)
    if name == "casa":
        from iotbench.defenses.casa import CasaDefense

        return CasaDefense(**kw)
    if name == "casa_v2":
        from iotbench.defenses.casa_v2 import CasaV2Defense

        return CasaV2Defense(**kw)
    raise ValueError(f"unknown defense {name!r}; known: {sorted(BASELINES)}")
