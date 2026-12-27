"""Shipped recipes, targets and every CLI subcommand, end to end."""
import glob
import importlib
import io
import os
import tomllib
import unittest
from contextlib import redirect_stdout

import _bootstrap  # noqa: F401
from poe2_craftsim.cli import main as cli_main
from poe2_craftsim.exact import (
    solve_mdp,
)
from poe2_craftsim.model import (
    load_json,
)
from poe2_craftsim.sim import load_prices, simulate
from support import ROOT, RingPoolTestCase


class CliTests(RingPoolTestCase):
    def test_all_shipped_recipes_and_targets(self):
        recipes = sorted(glob.glob(os.path.join(ROOT, "recipes", "*.json")))
        self.assertGreaterEqual(len(recipes), 4)
        for rp in recipes:
            res = simulate(rp, ROOT, n=400, batch=10, seed=1, quiet=True)
            self.assertGreater(res["cost"], 0, rp)

        targets = sorted(glob.glob(os.path.join(ROOT, "targets", "*.json")))
        self.assertGreaterEqual(len(targets), 2)
        for tp in targets:
            spec = load_json(tp)
            prices = load_prices(ROOT, spec)
            res = solve_mdp(spec, self.pool, prices, mc_rollouts=4000, seed=42)
            rel_err = abs(res["mc_mean_ex"] - res["expected_cost_ex"]) / res["expected_cost_ex"]
            self.assertLess(rel_err, 0.07, tp)

    def test_cli_subcommands_smoke(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            cli_main([
                "odds",
                "--mods", "Adds 4 to 55 Lightning Damage to Attacks; +34% to Fire Resistance; 17% increased Rarity of Items found",
                "--target", "all_res,ltng_res,cold_res",
                "--max-tier", "2",
                "--side", "suffix",
                "--prices", os.path.join(ROOT, "data", "prices_day3.json"),
            ])
            cli_main([
                "value",
                "Adds 15 to 26 Physical Damage to Attacks; Adds 4 to 66 Lightning Damage to Attacks; +34% to Fire Resistance; +15% to all Elemental Resistances; 17% increased Rarity of Items found",
                "--values", os.path.join(ROOT, "data", "values_attack_ring_day3.json"),
                "--prices", os.path.join(ROOT, "data", "prices_day3.json"),
            ])
            cli_main([
                "trace",
                os.path.join(ROOT, "recipes", "keyson_day3_attack_nolight.json"),
                "--n", "2",
                "--seed", "1",
            ])
        out = buf.getvalue()
        self.assertIn("Exact Next-Step Odds", out)
        self.assertIn("Matched rule:", out)
        self.assertIn("Item #1", out)

    def test_cli_odds_new_flags_and_sweetspot_smoke(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            cli_main([
                "odds",
                "--target", "all_res",
                "--max-tier", "1",
                "--side", "suffix",
                "--block", "light_radius,life_regen",
                "--prices", os.path.join(ROOT, "data", "prices_day3.json"),
            ])
            cli_main([
                "odds",
                "--target", "all_res,life",
                "--max-tier", "2",
                "--side-split",
                "--prices", os.path.join(ROOT, "data", "prices_day3.json"),
            ])
            cli_main([
                "sweetspot",
                "--target", "all_res",
                "--max-tier", "1",
                "--side", "suffix",
            ])
        out = buf.getvalue()
        self.assertIn("Mod block (life_regen, light_radius):", out)
        self.assertIn("63/80/90%", out)
        self.assertIn("50/50 side-split", out)
        self.assertIn("Greater Exalt Omen", out)
        self.assertIn("Optimal ilvl Sweetspot", out)
        self.assertIn("Dilution traps avoided", out)

    def test_version_matches_pyproject(self):
        """Package __version__ matches pyproject.toml version (0.3.0)."""
        import poe2_craftsim

        with open(os.path.join(ROOT, "pyproject.toml"), encoding="utf-8") as f:
            txt = f.read()
        self.assertIn(f'version = "{poe2_craftsim.__version__}"', txt)
        self.assertEqual(poe2_craftsim.__version__, "0.3.0")

    def test_installed_command_points_at_the_cli(self):
        with open(os.path.join(ROOT, "pyproject.toml"), "rb") as f:
            target = tomllib.load(f)["project"]["scripts"]["poe2-craftsim"]
        module, function = target.split(":")
        self.assertIs(getattr(importlib.import_module(module), function), cli_main)

    def test_every_source_file_is_in_the_readme_layout(self):
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            layout = f.read().split("## Repo Layout")[1]
        for path in glob.glob(os.path.join(ROOT, "src", "poe2_craftsim", "[a-z]*.py")):
            self.assertIn(f"  {os.path.basename(path)} ", layout)


if __name__ == "__main__":
    unittest.main()
