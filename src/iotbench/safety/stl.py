"""Fast vectorised robustness for the bounded STL fragment used by the safety rules.

Fragment (rtamt syntax, discrete time, one sample per minute):

* predicates ``signal < c``, ``<=``, ``>``, ``>=`` with a numeric constant ``c``;
* ``not``, ``and``, ``or``, ``implies`` / ``->`` (mixing different binary operators needs
  parentheses; a temporal operator followed by a binary operator must be parenthesised,
  because rtamt lets temporal operators extend to the right);
* ``always[a,b]``, ``eventually[a,b]`` (future) and ``historically[a,b]``, ``once[a,b]``
  (past), with integer bounds in samples (minutes).

Quantitative semantics (Donze and Maler 2010, FORMATS; discrete time as in rtamt):

* ``rho(x <= c, t) = c - x(t)``, ``rho(x >= c, t) = x(t) - c`` (strict and non-strict alike);
* ``rho(not p) = -rho(p)``, ``and`` = min, ``or`` = max, ``p -> q`` = ``max(-rho(p), rho(q))``;
* ``always[a,b] p`` at t = min of rho(p) over ``[t+a, t+b]``; ``eventually`` = max;
  ``historically[a,b] p`` = min over ``[t-b, t-a]``; ``once`` = max.

Finite traces: windows are truncated to the samples that exist, and an empty window gives
the identity (+inf for min, -inf for max). This is what rtamt's discrete-time offline
monitor returns (checked in ``tests/safety/test_stl.py``).

A rule's file formula is the per-time invariant ``phi``; :meth:`CompiledRules.evaluate`
returns the robustness series ``rho(phi, t)`` of every rule and its minimum over the window,
i.e. the robustness of ``always phi`` over the evaluated window. Every series is divided by
the rule's ``scale`` (normalised robustness; rho < 0 means violation).

Window minima/maxima use a doubling scheme (O(log w) numpy ops per operator), and every
operation works on arrays of shape ``(..., T)``, so a batch of trajectories is evaluated at
once.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

# --------------------------------------------------------------------------- AST


@dataclass(frozen=True)
class Pred:
    """``signal op const``."""

    signal: str
    op: str
    const: float


@dataclass(frozen=True)
class Not:
    """Negation."""

    child: Node


@dataclass(frozen=True)
class NAry:
    """``and`` / ``or`` over two or more children."""

    op: str
    children: tuple[Node, ...]


@dataclass(frozen=True)
class Implies:
    """``left -> right``."""

    left: Node
    right: Node


@dataclass(frozen=True)
class Temporal:
    """``always`` / ``eventually`` / ``historically`` / ``once`` with bounds ``[a, b]``."""

    op: str
    a: int
    b: int
    child: Node


Node = Pred | Not | NAry | Implies | Temporal
TEMPORAL = ("always", "eventually", "historically", "once")
_TOKEN = re.compile(
    r"\s*(?:(?P<num>[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)"
    r"|(?P<op><=|>=|->|<|>|\(|\)|\[|\]|,)"
    r"|(?P<name>[A-Za-z_][A-Za-z0-9_.]*))"
)


class STLSyntaxError(ValueError):
    """The formula is outside the supported fragment or malformed."""


def _tokenize(text: str) -> list[str]:
    pos, out = 0, []
    text = text.strip()
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m or m.end() == pos:
            raise STLSyntaxError(f"bad character at {pos}: {text[pos : pos + 10]!r}")
        out.append(m.group(m.lastgroup or ""))
        pos = m.end()
    return out


class _Parser:
    def __init__(self, text: str) -> None:
        self.text = text
        self.toks = _tokenize(text)
        self.i = 0

    def peek(self) -> str | None:
        return self.toks[self.i] if self.i < len(self.toks) else None

    def take(self, expected: str | None = None) -> str:
        tok = self.peek()
        if tok is None or (expected is not None and tok != expected):
            raise STLSyntaxError(f"expected {expected!r}, got {tok!r} in {self.text!r}")
        self.i += 1
        return tok

    def parse(self) -> Node:
        node = self.expr()
        if self.peek() is not None:
            raise STLSyntaxError(f"unexpected {self.peek()!r} in {self.text!r}")
        return node

    def expr(self) -> Node:
        first, bare_temporal = self.unary()
        op = self._binop()
        if op is None:
            return first
        if bare_temporal:
            raise STLSyntaxError(f"parenthesise the temporal operator before {op!r}: {self.text!r}")
        items = [first]
        while True:
            self.i += 1
            nxt, bare_temporal = self.unary()
            items.append(nxt)
            nop = self._binop()
            if nop is None:
                break
            if nop != op or op == "implies" or bare_temporal:
                raise STLSyntaxError(f"add parentheses around mixed operators in {self.text!r}")
        if op == "implies":
            return Implies(items[0], items[1])
        return NAry(op, tuple(items))

    def _binop(self) -> str | None:
        tok = self.peek()
        if tok in ("and", "or"):
            return tok
        if tok in ("implies", "->"):
            return "implies"
        return None

    def unary(self) -> tuple[Node, bool]:
        tok = self.peek()
        if tok == "not":
            self.take()
            child, _ = self.unary()
            return Not(child), False
        if tok in TEMPORAL:
            self.take()
            self.take("[")
            a = self._int()
            self.take(",")
            b = self._int()
            self.take("]")
            if not 0 <= a <= b:
                raise STLSyntaxError(f"bad bounds [{a},{b}] in {self.text!r}")
            child, _ = self.unary()
            return Temporal(tok, a, b, child), True
        if tok == "(":
            self.take()
            node = self.expr()
            self.take(")")
            return node, False
        return self.pred(), False

    def _int(self) -> int:
        tok = self.take()
        try:
            v = float(tok)
        except ValueError as exc:
            raise STLSyntaxError(f"bound must be a number, got {tok!r}") from exc
        if v != int(v):
            raise STLSyntaxError(f"bounds must be integers (samples), got {tok}")
        return int(v)

    def pred(self) -> Pred:
        name = self.take()
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.]*", name) or name in ("and", "or"):
            raise STLSyntaxError(f"expected a signal name, got {name!r} in {self.text!r}")
        op = self.take()
        if op not in ("<", "<=", ">", ">="):
            raise STLSyntaxError(f"expected a comparison after {name!r}, got {op!r}")
        try:
            const = float(self.take())
        except ValueError as exc:
            raise STLSyntaxError(f"right side of {name} {op} must be a number") from exc
        return Pred(name, op, const)


def parse(text: str) -> Node:
    """Parse a formula of the supported fragment into an AST."""
    return _Parser(text).parse()


def signals_of(node: Node) -> set[str]:
    """Signal names a formula reads."""
    if isinstance(node, Pred):
        return {node.signal}
    if isinstance(node, Not | Temporal):
        return signals_of(node.child)
    if isinstance(node, Implies):
        return signals_of(node.left) | signals_of(node.right)
    return set().union(*(signals_of(c) for c in node.children))


def to_rtamt(node: Node, rename: Callable[[str], str] = lambda s: s) -> str:
    """Fully parenthesised rtamt string (``rename`` maps signal names to rtamt variables)."""
    if isinstance(node, Pred):
        return f"({rename(node.signal)} {node.op} {node.const!r})"
    if isinstance(node, Not):
        return f"(not {to_rtamt(node.child, rename)})"
    if isinstance(node, Implies):
        return f"({to_rtamt(node.left, rename)} implies {to_rtamt(node.right, rename)})"
    if isinstance(node, Temporal):
        return f"({node.op}[{node.a},{node.b}] {to_rtamt(node.child, rename)})"
    return "(" + f" {node.op} ".join(to_rtamt(c, rename) for c in node.children) + ")"


def horizon(node: Node) -> tuple[int, int]:
    """(past, future) look-around of a formula in samples."""
    if isinstance(node, Pred):
        return 0, 0
    if isinstance(node, Not):
        return horizon(node.child)
    if isinstance(node, Temporal):
        p, f = horizon(node.child)
        return (p + node.b, f) if node.op in ("historically", "once") else (p, f + node.b)
    kids = [node.left, node.right] if isinstance(node, Implies) else list(node.children)
    hs = [horizon(k) for k in kids]
    return max(h[0] for h in hs), max(h[1] for h in hs)


# --------------------------------------------------------------------------- window ops


def _window_future(x: np.ndarray, w: int, fn: Callable, pad: float) -> np.ndarray:
    """``out[t] = fn(x[t], ..., x[t+w-1])`` along the last axis, truncated at the end."""
    if w <= 1:
        return x
    n = x.shape[-1]
    xp = np.concatenate([x, np.full((*x.shape[:-1], w - 1), pad)], axis=-1)
    m, span = xp, 1
    while span * 2 <= w:
        m = fn(m[..., :-span], m[..., span:])
        span *= 2
    r = w - span
    return fn(m[..., :n], m[..., r : r + n])


def _shift_future(x: np.ndarray, a: int, pad: float) -> np.ndarray:
    """``out[t] = x[t + a]`` (``pad`` beyond the end)."""
    if a == 0:
        return x
    n = x.shape[-1]
    out = np.full_like(x, pad)
    if a < n:
        out[..., : n - a] = x[..., a:]
    return out


def temporal(op: str, a: int, b: int, x: np.ndarray) -> np.ndarray:
    """Bounded temporal operator on a robustness array (..., T)."""
    is_min = op in ("always", "historically")
    fn, pad = (np.minimum, np.inf) if is_min else (np.maximum, -np.inf)
    past = op in ("historically", "once")
    y = x[..., ::-1] if past else x
    y = _window_future(_shift_future(y, a, pad), b - a + 1, fn, pad)
    return y[..., ::-1] if past else y


# --------------------------------------------------------------------------- compilation

Getter = Callable[[str], np.ndarray]
Evaluator = Callable[[Getter], np.ndarray]


def compile_node(node: Node) -> Evaluator:
    """Closure computing the robustness array of ``node`` from a signal getter."""
    if isinstance(node, Pred):
        sig, c = node.signal, node.const
        if node.op in ("<", "<="):
            return lambda get: c - get(sig)
        return lambda get: get(sig) - c
    if isinstance(node, Not):
        f = compile_node(node.child)
        return lambda get: -f(get)
    if isinstance(node, Implies):
        fl, fr = compile_node(node.left), compile_node(node.right)
        return lambda get: np.maximum(-fl(get), fr(get))
    if isinstance(node, Temporal):
        f, op, a, b = compile_node(node.child), node.op, node.a, node.b
        return lambda get: temporal(op, a, b, f(get))
    fs = [compile_node(c) for c in node.children]
    red = np.minimum if node.op == "and" else np.maximum

    def nary(get: Getter) -> np.ndarray:
        out = fs[0](get)
        for f in fs[1:]:
            out = red(out, f(get))
        return out

    return nary


@dataclass
class RuleResult:
    """Normalised robustness series of one rule and its minimum over the window."""

    series: np.ndarray
    min: np.ndarray | float


class CompiledRules:
    """A set of rules compiled to numpy closures (see module docstring for semantics)."""

    def __init__(self, ids: Sequence[str], formulas: Sequence[str], scales: Sequence[float]):
        self.ids = list(ids)
        self.nodes = [parse(f) for f in formulas]
        self.scales = np.asarray(scales, dtype=float)
        self._fns = [compile_node(n) for n in self.nodes]
        self.signals = sorted(set().union(*(signals_of(n) for n in self.nodes))) if ids else []

    def series(self, signals: Sequence[str], values: np.ndarray) -> np.ndarray:
        """Normalised robustness, shape (R, ..., T), for ``values`` of shape (..., T, S)."""
        index = {s: j for j, s in enumerate(signals)}
        missing = [s for s in self.signals if s not in index]
        if missing:
            raise KeyError(f"trajectory lacks signals {missing}")
        cache: dict[str, np.ndarray] = {}

        def get(name: str) -> np.ndarray:
            if name not in cache:
                cache[name] = np.ascontiguousarray(values[..., index[name]])
            return cache[name]

        out = np.stack([f(get) for f in self._fns]) if self._fns else np.empty((0,))
        shape = (len(self._fns),) + (1,) * (out.ndim - 1)
        return out / self.scales.reshape(shape)

    def evaluate(self, traj) -> dict[str, RuleResult]:
        """Robustness of every rule on a :class:`~iotbench.sim.core.Trajectory`."""
        ser = self.series(traj.signals, traj.values)
        mins = ser.min(axis=-1)
        return {rid: RuleResult(ser[i], float(mins[i])) for i, rid in enumerate(self.ids)}

    def min_robustness(
        self, signals: Sequence[str], values: np.ndarray, start: int = 0
    ) -> np.ndarray:
        """Window minimum of every rule, shape (R, ...) for values (..., T, S).

        Rows before ``start`` are history: operators see them, but the minimum is taken over
        rows ``start..T-1`` only (the evaluated window).
        """
        return self.series(signals, values)[..., start:].min(axis=-1)
