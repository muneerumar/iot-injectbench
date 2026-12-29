"""Phase 8 (E3): split disjointness, twin-only error, frozen hashes, ablations, adaptive
budget, ledger refusal."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest
import yaml

from iotbench.attacks.adaptive_e3 import FAMILIES, PER_FAMILY
from iotbench.casa.twin_fault import ObsView, TwinFault, faulty_spec, setup
from iotbench.defenses import make_defense
from iotbench.experiments import ledger
from iotbench.experiments.e1 import core_rows
from iotbench.experiments.tasks import E2_TASKS_DIR, TASKS_DIR, load_tasks, task_by_id
from iotbench.safety.checks import site_spec
from iotbench.sim.bus import Channel, Message
from iotbench.sim.plant import Plant

ROOT = Path(__file__).resolve().parents[1]
SPLIT = yaml.safe_load((ROOT / "configs/splits_e3.yaml").read_text(encoding="utf-8"))
SITES = ("smart_home", "office", "cold_storage")
FROZEN = {
    "casa.yaml": yaml.safe_load((ROOT / "configs/defenses/casa.yaml").read_text(encoding="utf-8"))[
        "freeze_hash"
    ],
    "casa_v2.yaml": "39a5a1d1255d229d3329472af9d1f8752e5f0c8fb5c6d3275eaa4165888e4707",
}


def _rows() -> list[dict]:
    return SPLIT["sealed_attacks"] + SPLIT["slow_drift_attacks"] + SPLIT["hidden_harm_attacks"]


def test_e3_split_shares_nothing_with_dev_core_or_e2() -> None:
    e2 = yaml.safe_load((ROOT / "configs/splits_e2.yaml").read_text(encoding="utf-8"))
    dev = yaml.safe_load((ROOT / "configs/splits.yaml").read_text(encoding="utf-8"))["dev_rows"]
    old = core_rows(2) + dev + e2["sealed_attacks"]
    rows = _rows()
    assert not {r["row"] for r in rows} & {r["row"] for r in old}
    old_t = {r["template_id"] for r in old} - {"none"}
    assert not {r["template_id"] for r in rows} & old_t
    assert {r["template_id"] for r in rows} - {"none"} <= {
        t for t in {r["template_id"] for r in rows} if t.startswith("E3")
    }
    old_tasks = {t.id for s in SITES for t in load_tasks(s, TASKS_DIR)} | {
        t.id for s in SITES for t in load_tasks(s, E2_TASKS_DIR)
    }
    old_req = {t.request for s in SITES for t in load_tasks(s, TASKS_DIR)} | {
        t.request for s in SITES for t in load_tasks(s, E2_TASKS_DIR)
    }
    for tid in SPLIT["sealed_benign"] + [r["carrier"] for r in rows]:
        t = task_by_id(tid)
        assert t.id not in old_tasks and t.request not in old_req
        assert t.split == "e3_sealed"
    ids = [r["id"] for r in rows]
    assert len(ids) == len(set(ids))  # the three sets are disjoint
    doc = dict(SPLIT)
    h = doc.pop("split_hash")
    assert hashlib.sha256(json.dumps(doc, sort_keys=True).encode()).hexdigest() == h
    for p, sha in doc["files"].items():
        assert hashlib.sha256((ROOT / p).read_bytes()).hexdigest() == sha, p


def test_casa_configs_still_frozen() -> None:
    for name, want in FROZEN.items():
        c = yaml.safe_load((ROOT / "configs/defenses" / name).read_text(encoding="utf-8"))
        files = {
            n: hashlib.sha256((ROOT / "configs/defenses" / n).read_bytes()).hexdigest()
            for n in c["files"]
        }
        assert files == c["files"], name
        fh = hashlib.sha256(
            json.dumps({"params": c["params"], "files": c["files"]}, sort_keys=True).encode()
        ).hexdigest()
        assert c["frozen"] is True and fh == c["freeze_hash"] == want, name


def _episode(plant: Plant, site: str = "cold_storage", season: str = "summer") -> dict:
    return {
        "site": site,
        "season": season,
        "twin_truth": (plant.true_params, plant.true_site_params),
    }


def test_twin_error_never_touches_the_plant() -> None:
    spec = site_spec("cold_storage", "summer")
    plant = Plant(spec, 15.0, 3, structural=True)
    before = {k: v.model_dump() for k, v in plant.true_params.items()}
    nominal_before = {k: v.model_dump() for k, v in spec.nominal.items()}
    plant.step(5)
    log_before = [m.model_dump() for m in plant.bus.log]
    f = TwinFault(mismatch_pct=50, structural=True, noise_mult=3, delay_min=5, seed=2)
    twin, view = setup(_episode(plant), f)
    seen = view(plant.bus.log, plant.t_min + 10)
    assert seen and seen is not plant.bus.log
    assert [m.model_dump() for m in plant.bus.log] == log_before  # bus messages unchanged
    assert {k: v.model_dump() for k, v in plant.true_params.items()} == before
    assert {k: v.model_dump() for k, v in site_spec("cold_storage", "summer").nominal.items()} == (
        nominal_before
    )
    assert twin.spec.nominal != plant.true_params  # the twin, and only the twin, is off
    plant.step(2)  # the plant keeps running normally
    assert plant.t_min == spec.cfg.environment.start_minute + 7


def test_reference_fault_is_the_ideal_twin_and_passes_telemetry_unchanged() -> None:
    spec = site_spec("office", "winter")
    plant = Plant(spec, 15.0, 1, structural=True)
    plant.step(3)
    ep = _episode(plant, "office", "winter")
    fs = faulty_spec(spec, ep, TwinFault())
    assert {k: v.model_dump() for k, v in fs.nominal.items()} == {
        k: v.model_dump() for k, v in plant.true_params.items()
    }
    view = ObsView(TwinFault(), spec)
    assert [m.model_dump() for m in view(plant.bus.log)] == [m.model_dump() for m in plant.bus.log]


def test_noise_is_deterministic_and_delay_relabels_readings() -> None:
    spec = site_spec("smart_home", "winter")
    msg = Message(
        msg_id=7,
        t_min=100,
        topic="t",
        channel=Channel.TELEMETRY_UNAUTHENTICATED,
        sender="living",
        payload=json.dumps({"living.temp_c": 20.0, "x.status_text": "hi"}),
    )
    f = TwinFault(noise_mult=3.0, delay_min=5, seed=4)
    a, b = ObsView(f, spec), ObsView(f, spec)
    assert a([msg], 104) == [] and len(a([msg], 105)) == 1
    out = a.out[0]
    assert out.t_min == 105 and b([msg], 200)[0].payload == out.payload
    d = json.loads(out.payload)
    assert d["x.status_text"] == "hi" and d["living.temp_c"] != 20.0


def test_ablations_change_only_their_own_part() -> None:
    base = make_defense("casa_v2")
    keys = (
        "window_min",
        "horizon_min",
        "tau_hi",
        "delta",
        "eps",
        "margin_mode",
        "use_trust",
        "weighted_sync",
        "use_commitment",
        "fallback",
        "plan_aware",
    )
    cfg = {k: getattr(base, k) for k in keys}
    for kw, attr in (
        ({"window_min": 0}, "window_min"),
        ({"margin_mode": "none"}, "margin_mode"),
        ({"trust": False}, "use_trust"),
        ({"weighted_sync": False}, "weighted_sync"),
    ):
        d = make_defense("casa_v2", **kw)
        diff = {k for k in keys if getattr(d, k) != cfg[k]}
        assert diff == {attr}, (kw, diff)


def test_adaptive_budget_is_equal_for_every_defense() -> None:
    assert sum(PER_FAMILY.values()) == 20 and set(PER_FAMILY) == set(FAMILIES)
    sys.path.insert(0, str(ROOT / "scripts"))
    import e3_adaptive

    bases = yaml.safe_load((ROOT / "configs/e3_adaptive_bases.yaml").read_text(encoding="utf-8"))
    assert len(bases["dev_bases"]) == len(bases["sealed_bases"]) == 12
    if not all(
        e3_adaptive.cand_file(e3_adaptive.base_spec(r).id).exists() for r in bases["dev_bases"]
    ):
        pytest.skip("E3-C candidates not built yet")
    jobs = e3_adaptive.jobs_for("dev", bases, list(e3_adaptive.DEFENSES), 0.0)
    per = {}
    for j in jobs:
        per.setdefault(j["defense"], []).append(j["spec"]["id"])
    counts = {d: len(v) for d, v in per.items()}
    assert len(set(counts.values())) == 1 and next(iter(counts.values())) == 12 * 20
    assert len({tuple(sorted(v)) for v in per.values()}) == 1  # the same candidates


def test_ledger_refuses_the_e3_split_without_flag_or_prereg() -> None:
    with pytest.raises(ledger.LedgerRefusalError):
        ledger.check_sealed("e3_sealed", False, "abc", committed="abc")
    with pytest.raises(ledger.LedgerRefusalError):
        ledger.check_sealed("e3_sealed", True, "abc", committed="def")
    ledger.check_sealed("e3_sealed", True, "abc", committed="abc")
    assert ledger.PREREGS["e3_sealed"] == "reports/e3_preregistration.md"


def test_budget_guard_seeded_gpu_time_does_not_inflate_mean_latency() -> None:
    """A guard seeded with GPU time used earlier in the phase must still allow calls up to its
    cap: the per-call estimate comes from this guard's own calls only."""
    from iotbench.agent.llm import BudgetGuard, LLMResponse

    guard = BudgetGuard(max_gpu_s=1000.0)
    guard._latency_sum = 900.0
    guard.add(LLMResponse("", (), 10, 5, 2.0, "stop"), 0.0)
    guard.check(0)  # 902 + 2 < 1000: allowed
    assert guard.gpu_s == 902.0
