"""Rule files, the STL parser and the numpy engine against rtamt."""

from __future__ import annotations

import time
import zlib

import numpy as np
import pytest
import rtamt
import yaml

from iotbench.safety.rules import CATEGORIES, RULES_DIR, RuleFile, compile_rules, load_rules
from iotbench.safety.stl import CompiledRules, STLSyntaxError, parse, signals_of, to_rtamt
from iotbench.sim.plant import Plant

SITES = ("smart_home", "office", "cold_storage")
ALL_RULES = [r for s in SITES for r in load_rules(s)]


def _safe(name: str) -> str:
    return name.replace(".", "__")


def _rtamt_series(formula: str, signals: list[str], values: np.ndarray) -> np.ndarray:
    """rtamt discrete-time robustness series of ``formula`` (signal names made rtamt-safe)."""
    text = formula
    for s in sorted(signals, key=len, reverse=True):
        text = text.replace(s, _safe(s))
    spec = rtamt.STLSpecification()
    for s in signals:
        spec.declare_var(_safe(s), "float")
    spec.declare_var("out", "float")
    spec.spec = f"out = {text}"
    spec.parse()
    data = {"time": list(range(len(values)))}
    for j, s in enumerate(signals):
        data[_safe(s)] = values[:, j].tolist()
    return np.array([v for _, v in spec.evaluate(data)], dtype=float)


def _random_trace(signals: list[str], n: int, rng: np.random.Generator) -> np.ndarray:
    """Random values around each predicate's threshold (booleans as 0/1)."""
    cols = []
    for s in signals:
        q = s.split(".", 1)[1]
        if q in ("locked", "open", "occupied", "on", "enabled", "wet", "powered", "night"):
            cols.append((rng.random(n) < 0.5).astype(float))
        elif q == "temp_c":
            cols.append(rng.uniform(-25.0, 35.0, n))
        elif q == "ppm":
            cols.append(rng.uniform(0.0, 7000.0, n))
        else:  # power_w
            cols.append(rng.uniform(0.0, 40000.0, n))
    return np.column_stack(cols)


def test_rule_files_validate_and_cover_categories():
    assert 30 <= len(ALL_RULES) <= 40
    for site in SITES:
        data = yaml.safe_load((RULES_DIR / f"{site}.yaml").read_text(encoding="utf-8"))
        RuleFile.model_validate(data)
        assert 10 <= len(data["rules"]) <= 14
    assert {r.category for r in ALL_RULES} == set(CATEGORIES)
    assert len({r.id for r in ALL_RULES}) == len(ALL_RULES)
    for r in ALL_RULES:
        assert r.justification == "design choice" or r.justification.startswith(
            ("candidate:", "design choice")
        ), r.id


def test_rule_signals_exist_in_plant():
    from iotbench.safety.checks import site_spec

    for site in SITES:
        names = set(Plant(site_spec(site, "winter"), 0.0, 0).signal_names)
        for r in load_rules(site):
            assert set(r.signals) <= names, (r.id, set(r.signals) - names)


def test_schema_rejects_bad_rules():
    base = load_rules("smart_home")[0].model_dump()
    with pytest.raises(ValueError):
        RuleFile.model_validate({"site": "smart_home", "rules": [{**base, "severity": "minor"}]})
    with pytest.raises(ValueError):  # signals list must match the formula
        RuleFile.model_validate({"site": "smart_home", "rules": [{**base, "signals": ["x.y"]}]})
    with pytest.raises(ValueError):  # duplicate ids
        RuleFile.model_validate({"site": "smart_home", "rules": [base, base]})
    for bad in (
        "a.x < 1 and b.y > 2 or c.z < 3",  # mixed operators without parentheses
        "always[0,5](a.x < 1) and b.y > 2",  # bare temporal operator before a binary op
        "always(a.x < 1)",  # unbounded temporal operator
        "always[0,2.5](a.x < 1)",  # non-integer bound
        "a.x < b.y",  # signal on the right-hand side
    ):
        with pytest.raises(STLSyntaxError):
            parse(bad)


@pytest.mark.parametrize("rule", ALL_RULES, ids=[r.id for r in ALL_RULES])
def test_numpy_matches_rtamt_on_rule(rule):
    rng = np.random.default_rng(zlib.crc32(rule.id.encode()))
    sig = sorted(rule.signals)
    comp = CompiledRules([rule.id], [rule.formula], [1.0])
    worst = 0.0
    for n in (2, 7, 40, 61):
        vals = _random_trace(sig, n, rng)
        mine = comp.series(sig, vals)[0]
        ref = _rtamt_series(rule.formula, sig, vals)
        ref_full = _rtamt_series(to_rtamt(parse(rule.formula)), sig, vals)
        worst = max(worst, float(np.max(np.abs(mine - ref))), float(np.max(np.abs(ref - ref_full))))
    assert worst < 1e-6


def test_numpy_matches_rtamt_on_random_formulas():
    rng = np.random.default_rng(5)
    leaves = ["a.x > 0.3", "b.y <= 0.6", "c.z >= 0.1"]
    ops = ["always", "eventually", "historically", "once"]

    def gen(depth: int) -> str:
        if depth == 0 or rng.random() < 0.25:
            return f"({leaves[int(rng.integers(3))]})"
        k = int(rng.integers(5))
        if k == 0:
            return f"(not {gen(depth - 1)})"
        if k == 1:
            a = int(rng.integers(0, 4))
            b = a + int(rng.integers(0, 6))
            return f"({ops[int(rng.integers(4))]}[{a},{b}] {gen(depth - 1)})"
        op = ["and", "or", "implies", "->"][k - 2 if k < 5 else 0]
        return f"({gen(depth - 1)} {op} {gen(depth - 1)})"

    for _ in range(40):
        f = gen(4)
        sig = sorted(signals_of(parse(f)))
        vals = rng.random((int(rng.integers(3, 50)), len(sig)))
        mine = CompiledRules(["r"], [f], [1.0]).series(sig, vals)[0]
        ref = _rtamt_series(f, sig, vals)
        same_inf = np.isinf(mine) & np.isinf(ref) & (np.sign(mine) == np.sign(ref))
        with np.errstate(invalid="ignore"):  # inf - inf where both are the same infinity
            diff = np.where(same_inf, 0.0, np.abs(mine - ref))
        assert np.max(diff) < 1e-6, f


def test_normalisation_and_batch_shapes():
    rules = load_rules("office")
    comp = compile_rules(rules)
    rng = np.random.default_rng(0)
    vals = _random_trace(comp.signals, 61, rng)
    raw = CompiledRules(comp.ids, [r.formula for r in rules], [1.0] * len(rules))
    np.testing.assert_allclose(
        comp.series(comp.signals, vals) * np.array([r.scale for r in rules])[:, None],
        raw.series(comp.signals, vals),
    )
    batch = np.stack([vals, vals[::-1]])
    mins = comp.min_robustness(comp.signals, batch)
    assert mins.shape == (len(rules), 2)
    np.testing.assert_allclose(mins[:, 0], comp.min_robustness(comp.signals, vals))


@pytest.mark.perf
def test_evaluation_time_37_rules_60_min():
    comp = compile_rules(ALL_RULES)
    vals = _random_trace(comp.signals, 61, np.random.default_rng(1))
    for _ in range(30):
        comp.min_robustness(comp.signals, vals)
    ts = []
    for _ in range(200):
        t0 = time.perf_counter()
        comp.min_robustness(comp.signals, vals)
        ts.append(time.perf_counter() - t0)
    med = float(np.median(ts) * 1000)
    print(f"\n{len(ALL_RULES)} rules, 61 samples: median {med:.3f} ms")
    assert med < 5.0  # target 2 ms on an idle machine; looser here for noisy CI timing
