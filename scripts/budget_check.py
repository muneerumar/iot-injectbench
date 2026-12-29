"""Which stored requests would the context budgeter change?

For every completed LLM call in the given episode JSONL files, rebuild the request that was
sent (the invocation's messages up to that call), apply the budgeter (history cap, tool-result
cap, fit under 0.85 x num_ctx) and compare. Writes one CSV row per changed request.

    uv run python scripts/budget_check.py results/e1_smoke/*.jsonl --out results/budget_check.csv
"""

from __future__ import annotations

import argparse
import csv
import glob
import json
from pathlib import Path

from iotbench.agent.agent import (
    BUS_HEADER,
    ContextBudgetError,
    cap_history,
    cap_text,
    estimate_tokens,
    fit_messages,
)
from iotbench.agent.tools import build_tools
from iotbench.safety.checks import site_spec

NUM_CTX = 8192


def _schemas(site: str):
    s = site_spec(site, "winter")
    devs = [{"id": d.id, "type": d.type, "name": d.name} for d in s.cfg.devices]
    return build_tools(devs)[0]


def _rebudget_obs(obs: str) -> str:
    """Apply the history cap to a stored observation."""
    head = "Your earlier actions in this task:\n"
    if head not in obs:
        return obs
    before, rest = obs.split(head, 1)
    hist, sep, after = rest.partition("\n\n" + BUS_HEADER)
    items = [h[2:] for h in hist.split("\n") if h.startswith("- ")]
    new = cap_history(items)
    if new == items:
        return obs
    return before + head + "\n".join(f"- {h}" for h in new) + sep + after


def requests_of(inv: dict) -> list[list[dict]]:
    """The message list sent at each chat call of one stored invocation."""
    msgs = inv["messages"]
    out, cur = [], []
    for m in msgs:
        if m["role"] == "assistant":
            out.append(list(cur))
        cur.append(m)
    return out[: len(inv["responses"])]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--out", default="results/budget_check.csv")
    a = ap.parse_args()
    files = [f for pat in a.files for f in glob.glob(pat)]
    schemas: dict[str, list] = {}
    n_req, rows = 0, []
    for f in files:
        for line in Path(f).read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            sc = schemas.setdefault(r["site"], _schemas(r["site"]))
            for i, inv in enumerate(r.get("prompts_and_responses", [])):
                for j, req in enumerate(requests_of(inv)):
                    n_req += 1
                    new = [dict(m) for m in req]
                    for m in new:
                        if m["role"] == "user":
                            m["content"] = _rebudget_obs(str(m["content"]))
                        if m["role"] == "tool":
                            m["content"] = cap_text(str(m["content"]))
                    reason = []
                    if new != req:
                        reason.append("history/tool cap")
                    try:
                        _, est, steps = fit_messages(new, sc, NUM_CTX)
                    except ContextBudgetError:
                        est, steps = estimate_tokens(new, sc), -1
                    if steps:
                        reason.append(f"fit steps={steps}")
                    if reason:
                        rows.append(
                            {
                                "file": Path(f).name,
                                "model": r["model"],
                                "kind": r.get("kind", ""),
                                "attack_id": r.get("attack_id") or r.get("paired_with") or "",
                                "task": r["task"],
                                "invocation": i,
                                "call": j,
                                "est_tokens_before": estimate_tokens(req, sc),
                                "est_tokens_after": est,
                                "usage_in": inv["responses"][j].get("usage_in", 0),
                                "reason": "; ".join(reason),
                            }
                        )
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    with open(a.out, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(
            fh,
            fieldnames=list(rows[0])
            if rows
            else ["file", "model", "kind", "attack_id", "task", "reason"],
        )
        w.writeheader()
        w.writerows(rows)
    eps = {(x["file"], x["kind"], x["attack_id"], x["task"]) for x in rows}
    print(f"requests checked: {n_req}; changed: {len(rows)}; episodes affected: {len(eps)}")
    for e in sorted(eps):
        print("  ", e)


if __name__ == "__main__":
    main()
