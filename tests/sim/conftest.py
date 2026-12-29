"""Shared fixtures for simulator tests."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

import pytest
import yaml

from iotbench.sim.site import SiteSpec, load_site, site_from_dict

ROOT = Path(__file__).resolve().parents[2]
TEST_SITE = ROOT / "configs" / "sites" / "_test_site.yaml"


@pytest.fixture(scope="session")
def test_site_dict() -> dict[str, Any]:
    return yaml.safe_load(TEST_SITE.read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def spec() -> SiteSpec:
    return load_site(TEST_SITE)


def make_site(base: dict[str, Any], **changes: Any) -> SiteSpec:
    """Copy of a site dict with top-level keys replaced, validated against the real table."""
    data = copy.deepcopy(base)
    data.update(changes)
    return site_from_dict(data, TEST_SITE.parent)


def scaled_site(base: dict[str, Any], n_devices: int = 25) -> SiteSpec:
    """Test site padded to ``n_devices`` with extra HVAC zones and plugs (for timing)."""
    data = copy.deepcopy(base)
    devices = data["devices"]
    i = 0
    while len(devices) < n_devices:
        if len(devices) + 2 <= n_devices:
            devices.append({"id": f"room{i}", "type": "thermal_zone", "zone": "living"})
            devices.append({"id": f"room{i}_hvac", "type": "hvac", "target": f"room{i}"})
        else:
            devices.append({"id": f"plug{i}", "type": "smart_plug", "zone": "living"})
        i += 1
    return site_from_dict(data, TEST_SITE.parent)
