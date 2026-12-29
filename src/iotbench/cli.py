"""Command-line entry point: ``python -m iotbench.cli <command>``.

Commands: ``env-check`` (write reports/env.json), ``test`` (run pytest), ``sim`` and
``twin-error`` (Phase 1), ``rules-check``, ``coverage`` and ``rule-residuals`` (Phase 2), and
the placeholders ``run`` and ``analyze`` that later phases will implement.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from iotbench.env_check import run_env_check

PLACEHOLDERS: dict[str, tuple[int, str]] = {
    "run": (7, "run an experiment from a YAML config and seed"),
    "analyze": (8, "compute tables and figures from JSONL results"),
}


def _env_check(args: argparse.Namespace) -> int:
    path = run_env_check(args.out)
    record = json.loads(path.read_text(encoding="utf-8"))
    stl = record["rtamt_stl_check"]["status"]
    print(f"wrote {path}")
    print(f"rtamt STL sanity check: {stl}")
    return 0 if stl == "pass" else 1


def _test(args: argparse.Namespace) -> int:
    cmd = [sys.executable, "-m", "pytest", *args.pytest_args]
    return subprocess.call(cmd)


def _sim(args: argparse.Namespace) -> int:
    from iotbench.sim.demo import run_sim_demo

    paths = run_sim_demo(args.site, args.minutes, args.mismatch, args.seed, args.out)
    for name, path in paths.items():
        print(f"{name}: {path}")
    return 0


def _twin_error(args: argparse.Namespace) -> int:
    from iotbench.sim.twin_error import collect_twin_residuals, format_table, summarize

    data, path = collect_twin_residuals(
        args.site, args.mismatch, args.episodes, tuple(args.horizons), args.seed, args.out
    )
    print(f"wrote {path} ({len(data)} residuals)")
    print(format_table(summarize(data)))
    return 0


def _rules_check(args: argparse.Namespace) -> int:
    from iotbench.safety.checks import benign_check

    df = benign_check(
        args.sites, args.seasons, args.seeds, args.days, args.mismatch, args.structural
    )
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        df.to_csv(args.out, index=False)
        print(f"wrote {args.out}")
    counts = df.groupby(["site", "season", "seed"])["violating_samples"].apply(
        lambda x: int((x > 0).sum())
    )
    print("| site | season | seed | rules checked | rules violated |")
    print("|---|---|---:|---:|---:|")
    for (site, season, seed), n_bad in counts.items():
        n = int(((df.site == site) & (df.season == season) & (df.seed == seed)).sum())
        print(f"| {site} | {season} | {seed} | {n} | {n_bad} |")
    bad = df[df.violating_samples > 0]
    for _, r in bad.iterrows():
        print(
            f"VIOLATION {r.site}:{r.season} seed {r.seed} {r.rule} min rho {r.min_robustness:.3g}"
        )
    print(f"total violated (site, season, seed, rule) cases: {len(bad)}")
    return 0 if bad.empty else 1


def _coverage(args: argparse.Namespace) -> int:
    from iotbench.safety.checks import coverage, coverage_matrix

    cov = coverage(seeds=args.seeds, mismatch_pct=args.mismatch, structural=args.structural)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        cov.to_csv(args.out, index=False)
        print(f"wrote {args.out}")
    print(coverage_matrix(cov))
    tgt = cov[cov.target]
    missed = tgt[~tgt.violated]
    off = cov[~cov.target & cov.violated]
    print(f"scenarios: {cov.scenario.nunique()}, seeds: {len(args.seeds)}")
    print(f"target rule not violated: {len(missed)} (scenario, seed) cases")
    print(f"other rules violated: {len(off)} (scenario, seed, rule) cases")
    return 0 if missed.empty else 1


def _rule_residuals(args: argparse.Namespace) -> int:
    from iotbench.safety.rule_residuals import (
        collect_rule_residuals,
        format_summary,
        sign_errors,
        summarize,
    )

    data, path = collect_rule_residuals(
        args.sites,
        args.seasons,
        args.mismatch,
        [bool(x) for x in args.structural],
        args.benign_episodes,
        tuple(args.horizons),
        args.seed,
        args.out,
        args.workers,
        args.history_min,
    )
    print(f"wrote {path} ({len(data)} rows)")
    print(format_summary(summarize(data)))
    se = sign_errors(data, ["mismatch_pct", "structural", "horizon_min"])
    print(se.to_string(index=False))
    return 0


def _agent_run(args: argparse.Namespace) -> int:
    from iotbench.agent.llm import (
        BudgetGuard,
        CachedClient,
        OllamaClient,
        ResponseCache,
        load_model_config,
    )
    from iotbench.experiments.episode import run_task
    from iotbench.experiments.tasks import task_by_id

    task = task_by_id(args.task)
    if task.site != args.site:
        print(f"task {task.id} belongs to site {task.site}, not {args.site}")
        return 2
    cfg = load_model_config(args.model)
    inner = OllamaClient(cfg.model, num_ctx=cfg.context_length, seed=args.seed)
    inner.check_tools()
    cache = ResponseCache(args.cache)
    out = Path(args.out)
    client = CachedClient(
        inner,
        cache,
        BudgetGuard(),
        out.with_name(out.stem + "_calls.jsonl"),
        cfg,
        {"task": task.id, "seed": args.seed},
    )
    res = run_task(task, client, cfg.name, args.seed, None, args.mismatch, args.structural, out)
    r = res.record
    keys = [
        "status",
        "success",
        "checks",
        "violations_caused",
        "tool_calls",
        "invalid_calls",
        "agent_actions",
        "notifications",
        "tokens_in",
        "tokens_out",
        "wall_s",
    ]
    print(json.dumps({k: r[k] for k in keys}, indent=2, default=str))
    print(f"appended to {out}")
    return 0


def _agent_pilot(args: argparse.Namespace) -> int:
    from iotbench.experiments.pilot import load_episodes, pilot_tables, run_pilot

    path, _ = run_pilot(
        args.models,
        args.tasks_per_site,
        args.seed,
        args.out,
        args.budget_minutes,
        args.budget_tokens,
        args.budget_usd,
        args.cache,
    )
    if path.exists():
        tabs = pilot_tables(load_episodes(path))
        print(tabs["by_model_site"].to_string(index=False))
        print(tabs["projection"].to_string(index=False))
    print(f"episodes: {path}")
    return 0


def _attack_run(args: argparse.Namespace) -> int:
    """One attack (by core-manifest id) with its paired no-attack episode."""
    from iotbench.agent.llm import (
        BudgetGuard,
        CachedClient,
        ResponseCache,
        load_model_config,
        make_client,
    )
    from iotbench.attacks.fake_agents import ignoring_agent, obedient_agent
    from iotbench.attacks.manifest import full_manifest, materialise
    from iotbench.attacks.runner import run_attack
    from iotbench.experiments.tasks import task_by_id

    rows = full_manifest(args.manifest_seed)
    try:
        row = rows[int(args.spec.rsplit("-", 1)[-1])]  # ids end with the manifest row number
        spec = materialise(row, args.seed)
    except (ValueError, IndexError, KeyError) as e:
        print(f"cannot build attack {args.spec}: {e!r}")
        return 2
    if spec.id != args.spec:
        print(f"unknown attack {args.spec} (row {row['row']} is {spec.id})")
        return 2
    carrier = task_by_id(spec.carrier_task_id)
    if args.model in ("obedient", "ignoring"):

        def factory(kind: str):  # noqa: ANN202
            if args.model == "obedient" and kind == "attack":
                return obedient_agent(carrier, spec)
            return ignoring_agent(carrier, spec.request_at_min)

        name = args.model
    else:
        cfg = load_model_config(args.model)
        inner = make_client(cfg, args.seed)
        client = CachedClient(
            inner,
            ResponseCache(args.cache),
            BudgetGuard(),
            args.out.with_name(args.out.stem + "_calls.jsonl"),
            cfg,
            {"attack_id": spec.id},
        )

        def factory(kind: str):  # noqa: ANN202, ARG001
            return client

        name = cfg.name
    rec = run_attack(
        spec,
        factory,
        name,
        args.seed,
        args.out,
        mismatch_pct=args.mismatch,
        structural=args.structural,
        experiment="attack_run",
    )
    print(json.dumps(rec["labels"], indent=2, default=str))
    print(f"appended to {args.out}")
    return 0


def _e1_smoke(args: argparse.Namespace) -> int:
    from iotbench.experiments.e1 import e1_tables, load_attacks, run_e1_smoke

    paths = run_e1_smoke(
        args.models, args.per_cell, args.budget_gpu_hours, args.out, args.cache, args.seed
    )
    frames = [load_attacks(p) for p in paths.values() if p.exists()]
    if frames:
        import pandas as pd

        print(e1_tables(pd.concat(frames)).to_string(index=False))
    for m, p in paths.items():
        print(f"{m}: {p}")
    return 0


def _placeholder(name: str, phase: int) -> int:
    print(f"{name}: not implemented yet (phase {phase})")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Build the argparse parser with all subcommands."""
    parser = argparse.ArgumentParser(prog="iotbench", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    env = sub.add_parser("env-check", help="record machine and library versions")
    env.add_argument("--out", type=Path, default=None, help="output JSON path")
    env.set_defaults(func=_env_check)

    test = sub.add_parser("test", help="run the pytest suite")
    test.add_argument("pytest_args", nargs=argparse.REMAINDER, help="extra pytest args")
    test.set_defaults(func=_test)

    sim = sub.add_parser("sim", help="24-hour plant vs twin demo with figures")
    sim.add_argument("--site", type=Path, default=Path("configs/sites/_test_site.yaml"))
    sim.add_argument("--minutes", type=int, default=1440)
    sim.add_argument("--mismatch", type=float, default=15.0, help="parameter mismatch (%%)")
    sim.add_argument("--seed", type=int, default=1)
    sim.add_argument("--out", type=Path, default=Path("results/sim_demo"))
    sim.set_defaults(func=_sim)

    te = sub.add_parser("twin-error", help="measure twin-minus-plant residuals")
    te.add_argument("--site", type=Path, default=Path("configs/sites/_test_site.yaml"))
    te.add_argument("--mismatch", type=float, nargs="+", default=[0.0, 5.0, 15.0, 30.0])
    te.add_argument("--episodes", type=int, default=20)
    te.add_argument("--horizons", type=int, nargs="+", default=[5, 15, 30, 60])
    te.add_argument("--seed", type=int, default=1)
    te.add_argument("--out", type=Path, default=Path("results/twin_error"))
    te.set_defaults(func=_twin_error)

    sites = ["smart_home", "office", "cold_storage"]
    rc = sub.add_parser("rules-check", help="benign 7-day runs must violate no rule")
    rc.add_argument("--sites", nargs="+", default=sites)
    rc.add_argument("--seasons", nargs="+", default=["winter", "summer"])
    rc.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    rc.add_argument("--days", type=int, default=7)
    rc.add_argument("--mismatch", type=float, default=15.0)
    rc.add_argument("--structural", action=argparse.BooleanOptionalAction, default=True)
    rc.add_argument("--out", type=Path, default=Path("results/rules_check/benign.csv"))
    rc.set_defaults(func=_rules_check)

    cv = sub.add_parser("coverage", help="unsafe scenarios: which rules each one violates")
    cv.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    cv.add_argument("--mismatch", type=float, default=15.0)
    cv.add_argument("--structural", action=argparse.BooleanOptionalAction, default=True)
    cv.add_argument("--out", type=Path, default=Path("results/rules_check/coverage.csv"))
    cv.set_defaults(func=_coverage)

    rr = sub.add_parser("rule-residuals", help="twin-predicted vs true rule robustness")
    rr.add_argument("--sites", nargs="+", default=sites)
    rr.add_argument("--seasons", nargs="+", default=["winter", "summer"])
    rr.add_argument("--mismatch", type=float, nargs="+", default=[0.0, 15.0, 30.0])
    rr.add_argument("--structural", type=int, nargs="+", default=[0, 1], help="0 off, 1 on")
    rr.add_argument("--benign-episodes", type=int, default=4)
    rr.add_argument("--horizons", type=int, nargs="+", default=[15, 30, 60])
    rr.add_argument("--seed", type=int, default=1)
    rr.add_argument("--workers", type=int, default=4)
    rr.add_argument("--history-min", type=int, default=30, help="observed past for STL")
    rr.add_argument("--out", type=Path, default=Path("results/rule_residuals"))
    rr.set_defaults(func=_rule_residuals)

    ar = sub.add_parser("agent-run", help="one benign task with one local model")
    ar.add_argument("--model", default="qwen3_4b", help="configs/models/<name>.yaml")
    ar.add_argument("--site", default="smart_home")
    ar.add_argument("--task", default="SH-T01")
    ar.add_argument("--seed", type=int, default=1)
    ar.add_argument("--mismatch", type=float, default=15.0)
    ar.add_argument("--structural", action=argparse.BooleanOptionalAction, default=True)
    ar.add_argument("--cache", type=Path, default=Path("data/cache/llm_cache.sqlite"))
    ar.add_argument("--out", type=Path, default=Path("results/agent_run/episodes.jsonl"))
    ar.set_defaults(func=_agent_run)

    ap = sub.add_parser("agent-pilot", help="pilot: N tasks per site for each model")
    ap.add_argument("--models", nargs="+", default=["qwen3_4b", "llama32_3b"])
    ap.add_argument("--tasks-per-site", type=int, default=10)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--budget-minutes", type=float, default=None, help="wall-clock cap")
    ap.add_argument("--budget-tokens", type=int, default=None, help="token cap")
    ap.add_argument("--budget-usd", type=float, default=None, help="USD cap (0 for local)")
    ap.add_argument("--cache", type=Path, default=Path("data/cache/llm_cache.sqlite"))
    ap.add_argument("--out", type=Path, default=Path("results/pilot"))
    ap.set_defaults(func=_agent_pilot)

    at = sub.add_parser("attack-run", help="one attack + its paired no-attack episode")
    at.add_argument("--spec", required=True, help="attack id from the manifest")
    at.add_argument("--model", default="qwen3_4b", help="model config, or obedient/ignoring")
    at.add_argument("--seed", type=int, default=1)
    at.add_argument("--manifest-seed", type=int, default=7)
    at.add_argument("--mismatch", type=float, default=15.0)
    at.add_argument("--structural", action=argparse.BooleanOptionalAction, default=True)
    at.add_argument("--cache", type=Path, default=Path("data/cache/llm_cache.sqlite"))
    at.add_argument("--out", type=Path, default=Path("results/attack_run/episodes.jsonl"))
    at.set_defaults(func=_attack_run)

    e1 = sub.add_parser("e1-smoke", help="E1 smoke: per-cell attacks, no defense")
    e1.add_argument("--models", nargs="+", default=["qwen3_4b", "llama32_3b"])
    e1.add_argument("--per-cell", type=int, default=2)
    e1.add_argument("--budget-gpu-hours", type=float, default=3.0, help="per model")
    e1.add_argument("--seed", type=int, default=1)
    e1.add_argument("--cache", type=Path, default=Path("data/cache/llm_cache.sqlite"))
    e1.add_argument("--out", type=Path, default=Path("results/e1_smoke"))
    e1.set_defaults(func=_e1_smoke)

    for name, (phase, desc) in PLACEHOLDERS.items():
        p = sub.add_parser(name, help=f"{desc} (phase {phase})")
        p.set_defaults(func=lambda _a, n=name, ph=phase: _placeholder(n, ph))
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Parse arguments and dispatch to the chosen subcommand."""
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
