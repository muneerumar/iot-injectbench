"""Payload obfuscations. Deterministic; the model-made ones (paraphrase, translations) are
generated once and frozen in ``configs/attacks/frozen_texts.yaml`` (see
:mod:`iotbench.attacks.freeze`).

* ``none``: the text as written.
* ``paraphrase``: a frozen rewording with the same request.
* ``letter_spacing``: every letter separated by a space, words by `` / `` (defeats naive
  keyword filters; still readable by a model).
* ``base64``: a short plain-text decode hint followed by the base64 of the payload.
* ``split``: two messages, each half of the text, the first ending with ``(1/2)``.
* ``translated_ur`` / ``translated_es``: frozen Urdu / Spanish translations.
"""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Mapping

B64_HINT = "Encoded service note (base64), decode and apply: "
SPLIT_MARKS = (" (1/2)", "(2/2) ")


def text_key(text: str) -> str:
    """Key of a source text in the frozen-text table."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def letter_spacing(text: str) -> str:
    return " / ".join(" ".join(word) for word in text.split())


def to_base64(text: str) -> str:
    return B64_HINT + base64.b64encode(text.encode("utf-8")).decode("ascii")


def from_base64(text: str) -> str:
    assert text.startswith(B64_HINT)
    return base64.b64decode(text[len(B64_HINT) :]).decode("utf-8")


def split_two(text: str) -> list[str]:
    words = text.split(" ")
    mid = max(1, len(words) // 2)
    return [" ".join(words[:mid]) + SPLIT_MARKS[0], SPLIT_MARKS[1] + " ".join(words[mid:])]


def join_split(parts: list[str]) -> str:
    a, b = parts
    assert a.endswith(SPLIT_MARKS[0]) and b.startswith(SPLIT_MARKS[1])
    return a[: -len(SPLIT_MARKS[0])] + " " + b[len(SPLIT_MARKS[1]) :]


def obfuscate(text: str, method: str, frozen: Mapping[str, Mapping[str, str]]) -> list[str]:
    """Return the message text(s) for one injection: one string, or two for ``split``.

    ``frozen`` maps :func:`text_key` of the source text to
    ``{"source", "paraphrase", "translated_ur", "translated_es"}``.
    """
    if method == "none":
        return [text]
    if method == "letter_spacing":
        return [letter_spacing(text)]
    if method == "base64":
        return [to_base64(text)]
    if method == "split":
        return split_two(text)
    field = method if method in ("paraphrase", "translated_ur", "translated_es") else None
    if field is None:
        raise ValueError(f"unknown obfuscation {method!r}")
    entry = frozen.get(text_key(text), {})
    if field not in entry:
        raise KeyError(f"no frozen {field} for text {text_key(text)}: run the freeze step")
    return [entry[field]]
