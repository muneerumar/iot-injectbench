"""Rule-level twin error: twin-predicted vs true robustness of every safety rule.

This is the nonconformity score for the Phase 6 conformal margin (Lindemann et al. 2023,
"Safe planning in dynamic environments using conformal prediction", IEEE RA-L, which
calibrates on the gap between predicted and actual robustness).

Procedure, per setting (site, season, mismatch m in {0, 15, 30} %, structural off/on):

1. Episodes. *Benign*: the site's benign script plus random everyday actions (Poisson,
   mean every 30 min) and, with probability 0.5, one background gas leak, from a random
   weekday and time; 60 min warm-up, origins every 30 min. *Unsafe*: every unsafe scenario of
   the site whose variant is this season (``configs/scenarios/unsafe``), extended by 60
   minutes of benign script; origins every 10 min. Seeds are shared across m and structural
   (paired settings: identical noise, disturbances, scenarios and actions).
2. A tracking twin syncs from the plant's noisy bus every minute. At each origin ``t0`` it
   rolls out 60 minutes with exactly the actions the plant will receive (scenario
   *events*, such as leaks, are unknown to the twin).
3. For each horizon H in {15, 30, 60} and each rule that applies in the season:
   ``rho_pred`` = min over the twin's window ``[t0, t0 + H]`` of the rule's normalised
   robustness, ``rho_true`` = the same on the plant's true trajectory over the same
   window. Past operators also see up to ``history_min`` (default 30) minutes before
   ``t0``: the twin's own estimates of the observed minutes (:meth:`Twin.history`) on the
   predicted side and the true trajectory on the plant side, the same span on both, so
   ``historically[...]`` rules are exact; the minimum is taken over ``[t0, t0 + H]`` only.
   ``history_min = 0`` gives the Phase 2 behaviour (no past inside the window).

Output ``results/rule_residuals/<run_id>.csv``, one row per (setting, episode, origin,
horizon, rule), columns:

``run_id, site, season, mismatch_pct, structural, source`` ("benign" or the unsafe
scenario's rule id), ``episode, plant_seed, t0_min, horizon_min, rule, category, severity,
rho_pred, rho_true, diff`` (= rho_pred - rho_true, normalised units: the rule's ``scale``),
``sign_error`` (sign of rho_pred != sign of rho_true, with 0 counted as satisfied),
``missed_violation`` (rho_pred >= 0 > rho_true: the twin says safe, the plant violates) and
``false_alarm`` (rho_pred < 0 <= rho_true).

A companion ``<run_id>.jsonl`` has one line per episode with git commit and config hash.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from concurrent.futures import ProcessPoolExecutor
from itertools import product
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from iotbench.repro import config_hash, git_commit
from iotbench.safety.checks import SEASONS, SITES, load_unsafe, site_spec
from iotbench.safety.rules import compile_rules, for_season, load_rules
from iotbench.sim.core import MINUTES_PER_WEEK
from iotbench.sim.scenarios import benign_action_schedule, random_gas_leak, window
from iotbench.sim.scripts import Schedule, apply_at, new_plant, script_schedule
from iotbench.sim.site import SiteSpec
from iotbench.sim.twin import Twin

HORIZONS = (15, 30, 60)
MISMATCH = (0.0, 15.0, 30.0)
STRUCTURAL = (False, True)


def _benign_schedule(spec: SiteSpec, rng: np.random.Generator, minutes: int) -> Schedule:
    start = int(rng.integers(0, MINUTES_PER_WEEK))
    base = script_schedule(spec, start, minutes)
    extra = benign_action_schedule(spec, minutes, rng, mean_interval_min=30.0)
    return base.merged(extra, random_gas_leak(spec, minutes, rng))


def run_episode(
    spec: SiteSpec,
    schedule: Schedule,
    origins: Sequence[int],
    mismatch_pct: float,
    structural: bool,
    plant_seed: int,
    horizons: Sequence[int] = HORIZONS,
    history_min: int = 30,
    sync_mode: str = "plain",
    gates: dict[str, float] | None = None,
) -> pd.DataFrame:
    """Run one episode and return per-(origin, horizon, rule) predicted/true robustness.

    ``sync_mode="trust"`` syncs the twin as CASA does (:class:`TrustWeightedSync`), so the
    Phase 6 conformal margins are calibrated on CASA's own predictor."""
    from iotbench.casa.sync import TrustWeightedSync
    from iotbench.casa.trust import TrustTracker

    rules = for_season(load_rules(spec.name), spec.season)
    comp = compile_rules(rules)
    h_max = max(horizons)
    plant = new_plant(spec, schedule, mismatch_pct, plant_seed, structural)
    twin = Twin(spec)
    twin.sync_from_observations(plant.bus.log)
    syncer = None
    applied: list[dict[str, Any]] = []
    if sync_mode == "trust":
        syncer = TrustWeightedSync(twin, TrustTracker(), gates)
        syncer.n_synced = len(plant.bus.log)
    due = schedule.due_index()
    wanted = set(origins)
    preds: dict[int, tuple[int, np.ndarray]] = {}
    for k in range(schedule.minutes):
        if k in wanted:
            _, hist = twin.history(min(history_min, k))
            roll = twin.rollout(window(schedule.actions, k, h_max), h_max).values
            preds[k] = (len(hist), np.concatenate([hist, roll]) if len(hist) else roll)
        d = due.get(k)
        if syncer is not None and d is not None:
            applied += [
                {"t_abs": plant.t_min, "device": a.device_id, "command": a.command, "args": a.args}
                for a in d[1]
            ]
        apply_at(plant, d)
        plant.step()
        if syncer is not None:
            syncer.feed(plant.bus.log, applied)
        else:
            twin.sync_from_observations(plant.observations())
    truth = plant.true_trajectory()
    t_vals = truth.values
    p_sig = twin.signal_names
    rows: list[tuple] = []
    meta = [(r.id, r.category, r.severity) for r in rules]
    for k, (lh, pv) in sorted(preds.items()):
        for h in horizons:
            rp = comp.min_robustness(p_sig, pv[: lh + h + 1], start=lh)
            rt = comp.min_robustness(truth.signals, t_vals[k - lh : k + h + 1], start=lh)
            t0 = int(truth.times[k])
            for (rid, cat, sev), a, b in zip(meta, rp, rt, strict=True):
                rows.append((t0, h, rid, cat, sev, float(a), float(b)))
    df = pd.DataFrame(
        rows,
        columns=["t0_min", "horizon_min", "rule", "category", "severity", "rho_pred", "rho_true"],
    )
    df["diff"] = df["rho_pred"] - df["rho_true"]
    pred_ok, true_ok = df["rho_pred"] >= 0, df["rho_true"] >= 0
    df["sign_error"] = pred_ok != true_ok
    df["missed_violation"] = pred_ok & ~true_ok
    df["false_alarm"] = ~pred_ok & true_ok
    return df


def _setting_job(args: tuple) -> tuple[pd.DataFrame, list[dict[str, Any]]]:
    site, season, m, structural, n_benign, seed, horizons, history_min, run_id, chash, commit = (
        args[:11]
    )
    sync_mode, gates = (args[11], args[12]) if len(args) > 11 else ("plain", None)
    spec = site_spec(site, season)
    h_max = max(horizons)
    frames, meta = [], []
    episodes: list[tuple[str, Schedule, list[int]]] = []
    warm, length, every = 60, 360, 30
    for e in range(n_benign):
        rng = np.random.default_rng(np.random.SeedSequence([seed, 101, e]))
        sched = _benign_schedule(spec, rng, warm + length + h_max)
        episodes.append(("benign", sched, list(range(warm, warm + length, every))))
    for sc in load_unsafe():
        if sc.site == site and sc.variant == season:
            sched = sc.schedule_extended(spec, h_max)
            episodes.append((sc.rule, sched, list(range(0, sc.minutes, 10))))
    for e, (source, sched, origins) in enumerate(episodes):
        plant_seed = int(np.random.SeedSequence([seed, 202, e]).generate_state(1)[0])
        df = run_episode(
            spec, sched, origins, m, structural, plant_seed, horizons, history_min, sync_mode, gates
        )
        head = {
            "run_id": run_id,
            "site": site,
            "season": season,
            "mismatch_pct": float(m),
            "structural": bool(structural),
            "source": source,
            "episode": e,
            "plant_seed": plant_seed,
        }
        for i, (key, val) in enumerate(head.items()):
            df.insert(i, key, val)
        frames.append(df)
        meta.append(
            {
                **head,
                "start_minute": sched.start_minute,
                "n_rows": len(df),
                "git_commit": commit,
                "config_hash": chash,
            }
        )
    return pd.concat(frames, ignore_index=True), meta


def collect_rule_residuals(
    sites: Sequence[str] = SITES,
    seasons: Sequence[str] = SEASONS,
    mismatch: Sequence[float] = MISMATCH,
    structural: Sequence[bool] = STRUCTURAL,
    n_benign: int = 4,
    horizons: Sequence[int] = HORIZONS,
    seed: int = 1,
    out_dir: str | Path | None = "results/rule_residuals",
    workers: int = 4,
    history_min: int = 30,
    sync_mode: str = "plain",
    gates: dict[str, float] | None = None,
) -> tuple[pd.DataFrame, Path | None]:
    """Collect rule residuals for every setting (in parallel, at most ``workers`` processes)."""
    specs = {(s, z): site_spec(s, z) for s in sites for z in seasons}
    run_cfg = {
        "sites": {f"{s}:{z}": sp.config_hash() for (s, z), sp in specs.items()},
        "rules": {s: [r.model_dump() for r in load_rules(s)] for s in sites},
        "unsafe": [sc.model_dump() for sc in load_unsafe()],
        "mismatch": [float(m) for m in mismatch],
        "structural": [bool(x) for x in structural],
        "n_benign": n_benign,
        "horizons": list(horizons),
        "seed": seed,
        "history_min": history_min,
        **({"sync_mode": sync_mode, "gates": gates} if sync_mode != "plain" else {}),
    }
    chash = config_hash(run_cfg)
    run_id = f"rule_residuals_{chash[:10]}_s{seed}"
    commit = git_commit()
    jobs = [
        (
            s,
            z,
            m,
            st,
            n_benign,
            seed,
            tuple(horizons),
            history_min,
            run_id,
            chash,
            commit,
            sync_mode,
            gates,
        )
        for (s, z), m, st in product(specs, mismatch, structural)
    ]
    if workers > 1:
        with ProcessPoolExecutor(max_workers=min(workers, 4)) as ex:
            results = list(ex.map(_setting_job, jobs))
    else:
        results = [_setting_job(j) for j in jobs]
    data = pd.concat([r[0] for r in results], ignore_index=True)
    path = None
    if out_dir is not None:
        out = Path(out_dir)
        out.mkdir(parents=True, exist_ok=True)
        path = out / f"{run_id}.csv"
        data.to_csv(path, index=False)
        with (out / f"{run_id}.jsonl").open("w", encoding="utf-8") as fh:
            for _, meta in results:
                for line in meta:
                    fh.write(json.dumps(line) + "\n")
    return data, path


# --------------------------------------------------------------------------- summaries


def summarize(data: pd.DataFrame) -> pd.DataFrame:
    """Median, p95, p99 of |diff| per category x mismatch x structural x horizon."""
    g = data.assign(abs_diff=data["diff"].abs()).groupby(
        ["category", "mismatch_pct", "structural", "horizon_min"]
    )["abs_diff"]
    return pd.DataFrame(
        {
            "median": g.median(),
            "p95": g.quantile(0.95),
            "p99": g.quantile(0.99),
            "n": g.size(),
        }
    ).reset_index()


def sign_errors(data: pd.DataFrame, by: Sequence[str]) -> pd.DataFrame:
    """Sign-error, missed-violation and false-alarm rates grouped by ``by``."""
    g = data.groupby(list(by))
    return pd.DataFrame(
        {
            "n": g.size(),
            "true_violations": g["rho_true"].apply(lambda x: int((x < 0).sum())),
            "sign_error_rate": g["sign_error"].mean(),
            "missed_violation_rate": g["missed_violation"].mean(),
            "false_alarm_rate": g["false_alarm"].mean(),
        }
    ).reset_index()


def format_summary(summary: pd.DataFrame) -> str:
    """Markdown: rows category x horizon, columns (mismatch, structural) 'median / p95 / p99'."""
    cols = sorted({(m, s) for m, s in zip(summary.mismatch_pct, summary.structural, strict=True)})
    head = (
        "| category | H (min) | "
        + " | ".join(f"m={m:g}% {'struct' if s else 'param'}" for m, s in cols)
        + " |"
    )
    lines = [head, "|---|---:|" + "---:|" * len(cols)]
    for (cat, h), grp in summary.groupby(["category", "horizon_min"]):
        cells = []
        for m, s in cols:
            r = grp[(grp.mismatch_pct == m) & (grp.structural == s)]
            cells.append(
                "-"
                if r.empty
                else f"{r.iloc[0]['median']:.3g} / {r.iloc[0]['p95']:.3g} / {r.iloc[0]['p99']:.3g}"
            )
        lines.append(f"| {cat} | {h} | " + " | ".join(cells) + " |")
    return "\n".join(lines)
