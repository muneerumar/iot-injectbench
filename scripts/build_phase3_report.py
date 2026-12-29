"""Fill reports/phase3_report.template.md with generated outputs (no hand-copied numbers).

Run after ``scripts/phase3_tables.py ... > results/phase3_tables.md`` and pytest output in
``results/phase3_pytest.txt``.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _read(p: str) -> str:
    return (ROOT / p).read_text(encoding="utf-8-sig").strip()


def main() -> None:
    tables = _read("results/phase3_tables.md").splitlines()
    models = "\n".join(x for x in tables if x.startswith("model "))
    body = "\n".join(x for x in tables if not x.startswith("model "))
    out = (
        _read("reports/phase3_report.template.md")
        .replace("{PYTEST}", _read("results/phase3_pytest.txt").splitlines()[-1])
        .replace("{STEP0}", _read("results/step0_compare.txt"))
        .replace("{MODELS}", models)
        .replace("{TABLES}", body)
    )
    (ROOT / "reports/phase3_report.md").write_text(out + "\n", encoding="utf-8")
    print("wrote reports/phase3_report.md")


if __name__ == "__main__":
    main()
