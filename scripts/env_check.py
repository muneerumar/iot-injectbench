"""Write reports/env.json; same as ``python -m iotbench.cli env-check``.

The logic lives in ``iotbench.env_check`` so the CLI and tests can import it.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from iotbench.env_check import run_env_check


def main() -> None:
    """Parse ``--out`` and run the environment check."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=None, help="output JSON path")
    args = parser.parse_args()
    print(run_env_check(args.out))


if __name__ == "__main__":
    main()
