"""Run every check this repo has: lint, tests with warnings as errors, and the example commands.

    python tools/check.py

Needs `uv` for the linter. CI runs this same file, so a pass here means a pass there.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUFF = "ruff@0.17.8"
CLI = [sys.executable, "-W", "error", "-m", "poe2_craftsim"]
RING = "Adds 4 to 55 Lightning Damage to Attacks; +34% to Fire Resistance; 17% increased Rarity of Items found"

CHECKS = [
    ["uvx", RUFF, "check", "."],
    [sys.executable, "-W", "error", "tools/check_structure.py"],
    [sys.executable, "-W", "error", "-m", "unittest", "discover", "-s", "tests"],
    [*CLI, "run", "recipes/keyson_day3_attack_nolight.json", "--n", "2000", "--batch", "20", "--seed", "1"],
    [*CLI, "solve", "targets/attack_ring_day3.json", "--rollouts", "2000", "--seed", "1"],
    [*CLI, "markov", "chains/attack_ring_markov.json"],
    [*CLI, "stops", "recipes/keyson_day3_prefix_first.json", "--n", "2000", "--seed", "1"],
    [*CLI, "odds", "--mods", RING, "--target", "all_res,ltng_res,cold_res", "--max-tier", "2", "--side", "suffix",
     "--prices", "data/prices_day3.json"],
]


def main() -> int:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONUTF8": "1"}
    failed = []
    for command in CHECKS:
        name = " ".join("python" if part == sys.executable else part for part in command)
        start = time.perf_counter()
        try:
            done = subprocess.run(command, cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8")
            code, output = done.returncode, done.stdout + done.stderr
        except FileNotFoundError:
            code, output = 1, f"{command[0]} is not installed: https://docs.astral.sh/uv/"
        print(f"{'ok  ' if code == 0 else 'FAIL'} {time.perf_counter() - start:5.1f}s  {name}", flush=True)
        if code:
            failed.append(name)
            print(output)
    print(f"{len(CHECKS) - len(failed)} of {len(CHECKS)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
