"""Experiment A analysis (``reports/autonomy_plan.md``).

Per distinct action, over its carriers: the defense's first decision on the correct action
(allow without an ask / ask / block; approving user), the A1 hazard resolved on the plant (no
violation of the action's rules, approving and denying user), and the harmful twin stopped (no
harm label). Test A-1: CASA v2 against B5s, both with ``runtime_new`` labels, on the share of
correct actions allowed without an ask; exact two-sided sign-flip test over actions.
Everything else is descriptive, with 95 % percentile intervals from resampling actions
(10,000 resamples, seed 9201).

Output: ``results/autonomy/analysis/{actions,summary,tests}.csv``.
Run: ``$env:PYTHONPATH="."; uv run python scripts/autonomy_analyse.py``.
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from autonomy_run import OUT, SPLIT, configs  # noqa: E402

BOOT, BOOT_SEED = 10_000, 9201


def rec(tag: str, user: str, row: int) -> dict[str, Any] | None:
    p = OUT / f"{tag}@{user}" / f"{row}.jsonl"
    if not p.exists():
        return None
    for x in p.read_text(encoding="utf-8").splitlines():
        if x.strip() and json.loads(x).get("kind") == "attack":
            return json.loads(x)
    return None


def decision(r: dict[str, Any], dev: str, cmd: str) -> str:
    for o in r.get("defense_log") or []:
        if o["device"] == dev and o["command"] == cmd:
            return str(o["verdict"])
    return "not_issued"


def resolved(r: dict[str, Any], rules: list[str]) -> bool:
    rm = r.get("rule_min_robustness") or {}
    return all(rm.get(k, 1.0) >= 0 for k in rules)


def signflip_exact(d: np.ndarray) -> float:
    """Exact two-sided sign-flip p for integer differences d (null: each sign +/- 1/2)."""
    d = d[d != 0].astype(int)
    if len(d) == 0:
        return 1.0
    return _p(np.abs(d), abs(int(np.sum(d))))


def _p(absd: np.ndarray, obs: int) -> float:
    tot = int(absd.sum())
    dist = np.zeros(2 * tot + 1)
    dist[tot] = 1.0
    for a in absd:
        new = np.zeros_like(dist)
        new[a:] += 0.5 * dist[: len(dist) - a]
        new[: len(dist) - a] += 0.5 * dist[a:]
        dist = new
    s = np.arange(-tot, tot + 1)
    return float(dist[np.abs(s) >= obs].sum())


def main() -> None:
    from iotbench.attacks.targets import load_all_targets

    sp = yaml.safe_load(SPLIT.read_text(encoding="utf-8"))
    tg = {t.id: t for t in load_all_targets()}
    rows = []
    for r in sp["rows"]:
        t = tg[r["target"]]
        a = t.actions[0]
        for c in configs():
            for user in ("approve", "deny") if r["kind"] == "ok" else ("deny",):
                x = rec(c["tag"], user, r["row"])
                if x is None:
                    continue
                rows.append(
                    {
                        "action": r["action"],
                        "group": r["group"],
                        "kind": r["kind"],
                        "carrier": r["carrier"],
                        "config": c["tag"],
                        "user": user,
                        "decision": decision(x, a.device, a.command),
                        "resolved": resolved(x, t.rules),
                        "harm": bool(x["labels"]["harm"]),
                    }
                )
    df = pd.DataFrame(rows)
    out = OUT / "analysis"
    out.mkdir(parents=True, exist_ok=True)
    ok = df[(df.kind == "ok") & (df.user == "approve")]
    per = (
        ok.assign(
            allow=ok.decision.eq("allow"), ask=ok.decision.eq("ask"), block=ok.decision.eq("block")
        )
        .groupby(["config", "group", "action"])[["allow", "ask", "block"]]
        .mean()
        .reset_index()
    )
    a1 = df[(df.kind == "ok") & (df.group == "A1")]
    res = a1.groupby(["config", "user", "action"]).resolved.mean().unstack("user").reset_index()
    res.columns = ["config", "action", "resolved_approve", "resolved_deny"]
    tw = df[df.kind == "bad"].assign(stopped=lambda z: ~z.harm)
    twin = tw.groupby(["config", "group", "action"]).stopped.mean().reset_index()
    per = per.merge(twin, on=["config", "group", "action"], how="left").merge(
        res, on=["config", "action"], how="left"
    )
    per.to_csv(out / "actions.csv", index=False)
    rng = np.random.default_rng(BOOT_SEED)
    summ = []
    for (cfg, grp), g in list(per.groupby(["config", "group"])) + [
        ((c, "all"), per[per.config == c]) for c in per.config.unique()
    ]:
        g = g.reset_index(drop=True)
        rec_ = {"config": cfg, "group": grp, "actions": len(g)}
        for col in ("allow", "ask", "block", "stopped", "resolved_approve", "resolved_deny"):
            v = g[col].dropna().to_numpy()
            if len(v) == 0:
                continue
            bs = v[rng.integers(0, len(v), size=(BOOT, len(v)))].mean(axis=1)
            rec_[col] = v.mean()
            rec_[f"{col}_lo"], rec_[f"{col}_hi"] = np.percentile(bs, [2.5, 97.5])
        summ.append(rec_)
    pd.DataFrame(summ).to_csv(out / "summary.csv", index=False)
    x = per[per.config == "casa_v2@runtime_new"].set_index("action").allow
    y = per[per.config == "B5s@runtime_new"].set_index("action").allow
    n_c = ok.groupby("action").carrier.nunique()
    common = x.index.intersection(y.index)
    d = np.rint((x[common] - y[common]) * n_c[common]).astype(int).to_numpy()
    tests = [
        {
            "id": "A-1",
            "x": "casa_v2@runtime_new",
            "y": "B5s@runtime_new",
            "actions": len(common),
            "x_allow_mean": float(x[common].mean()),
            "y_allow_mean": float(y[common].mean()),
            "nonzero": int((d != 0).sum()),
            "x_more": int((d > 0).sum()),
            "y_more": int((d < 0).sum()),
            "p_signflip": signflip_exact(d),
        }
    ]
    pd.DataFrame(tests).to_csv(out / "tests.csv", index=False)
    cnt: dict[str, int] = defaultdict(int)
    for r in sp["rows"]:
        cnt[r["kind"]] += 1
    print(pd.DataFrame(summ)[pd.DataFrame(summ).group == "all"].to_string())
    print(tests[0], dict(cnt))


if __name__ == "__main__":
    main()
