"""Tests for 3-to-1 Reforging Bench recovery & off-meta partial-hit resale bailout."""
import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout

import _bootstrap  # noqa: F401
import poe2_craftsim
from poe2_craftsim import (
    effective_bailout_value,
    effective_restart_cost_with_3_to_1,
    recycle_3_to_1_salvage_value,
)
from poe2_craftsim.cli import main as cli_main
from poe2_craftsim.exact import (
    effective_bailout_value as exact_effective_bailout_value,
)
from poe2_craftsim.exact import (
    effective_restart_cost_with_3_to_1 as exact_effective_restart_cost_with_3_to_1,
)
from poe2_craftsim.exact import (
    exact_add_distribution,
    solve_mdp,
)
from poe2_craftsim.exact import (
    recycle_3_to_1_salvage_value as exact_recycle_3_to_1_salvage_value,
)
from poe2_craftsim.markov import analyze_funnel_stops, evaluate_markov_recipe
from poe2_craftsim.model import Item, load_json
from poe2_craftsim.sim import simulate
from support import ROOT, RingPoolTestCase


class RecoveryMathTests(unittest.TestCase):
    def test_reexports_from_package_and_exact(self):
        self.assertIs(effective_restart_cost_with_3_to_1, exact_effective_restart_cost_with_3_to_1)
        self.assertIs(effective_bailout_value, exact_effective_bailout_value)
        self.assertIs(recycle_3_to_1_salvage_value, exact_recycle_3_to_1_salvage_value)
        self.assertIn("effective_restart_cost_with_3_to_1", poe2_craftsim.__all__)
        self.assertIn("effective_bailout_value", poe2_craftsim.__all__)
        self.assertIn("recycle_3_to_1_salvage_value", poe2_craftsim.__all__)

    def test_exact_two_thirds_restart_amortization(self):
        # Default (disabled) returns full base cost unchanged
        self.assertEqual(effective_restart_cost_with_3_to_1(300.0), 300.0)
        self.assertEqual(effective_restart_cost_with_3_to_1(300.0, recycle_3_to_1=False), 300.0)

        # Enabled on uncorrupted base amortizes restart cost by exactly 2/3 (33.33% savings)
        self.assertAlmostEqual(
            effective_restart_cost_with_3_to_1(300.0, recycle_3_to_1=True),
            200.0,
            places=12,
        )
        self.assertAlmostEqual(
            effective_restart_cost_with_3_to_1(540.0, recycle_3_to_1=True),
            360.0,
            places=12,
        )
        self.assertAlmostEqual(
            effective_restart_cost_with_3_to_1(100.0, recycle_3_to_1=True),
            100.0 * (2.0 / 3.0),
            places=12,
        )
        self.assertAlmostEqual(
            recycle_3_to_1_salvage_value(300.0, recycle_3_to_1=True),
            100.0,
            places=12,
        )
        # Optional reforge fee reduces net salvage and raises restart cost linearly
        self.assertAlmostEqual(
            effective_restart_cost_with_3_to_1(300.0, recycle_3_to_1=True, reforge_fee=5.0),
            205.0,
            places=12,
        )
        self.assertAlmostEqual(
            recycle_3_to_1_salvage_value(300.0, recycle_3_to_1=True, reforge_fee=5.0),
            95.0,
            places=12,
        )

    def test_corrupted_bricks_ineligible_for_3_to_1_reforging(self):
        # Corrupted guard: 3-to-1 Reforging Bench rejects corrupted items
        self.assertEqual(
            effective_restart_cost_with_3_to_1(300.0, recycle_3_to_1=True, corrupted=True),
            300.0,
        )
        self.assertEqual(
            recycle_3_to_1_salvage_value(300.0, recycle_3_to_1=True, corrupted=True),
            0.0,
        )
        self.assertEqual(
            effective_bailout_value(300.0, bailout_value=0.0, recycle_3_to_1=True, corrupted=True),
            0.0,
        )
        # Corrupted item can still be sold on trade for bailout_value, just not reforged 3-to-1
        self.assertEqual(
            effective_bailout_value(300.0, bailout_value=40.0, recycle_3_to_1=True, corrupted=True),
            40.0,
        )

    def test_effective_bailout_takes_best_of_resale_or_reforge(self):
        # Base 300 ex -> 3-to-1 salvage is 100 ex
        self.assertAlmostEqual(
            effective_bailout_value(300.0, bailout_value=0.0, recycle_3_to_1=True),
            100.0,
            places=12,
        )
        # Trade resale 60 ex < 100 ex salvage -> 3-to-1 wins
        self.assertAlmostEqual(
            effective_bailout_value(300.0, bailout_value=60.0, recycle_3_to_1=True),
            100.0,
            places=12,
        )
        # Trade resale 140 ex > 100 ex salvage -> selling wins (cannot both sell and reforge)
        self.assertAlmostEqual(
            effective_bailout_value(300.0, bailout_value=140.0, recycle_3_to_1=True),
            140.0,
            places=12,
        )
        # Partial-hit resale beats both
        self.assertAlmostEqual(
            effective_bailout_value(
                300.0, bailout_value=60.0, recycle_3_to_1=True, partial_hit_resale=180.0
            ),
            180.0,
            places=12,
        )

    def test_negative_inputs_raise_value_error(self):
        with self.assertRaises(ValueError):
            effective_restart_cost_with_3_to_1(-1.0, recycle_3_to_1=True)
        with self.assertRaises(ValueError):
            effective_restart_cost_with_3_to_1(100.0, recycle_3_to_1=True, reforge_fee=-2.0)
        with self.assertRaises(ValueError):
            effective_bailout_value(100.0, bailout_value=-5.0)
        with self.assertRaises(ValueError):
            effective_bailout_value(100.0, partial_hit_resale=-1.0)


class RecoveryEngineTests(RingPoolTestCase):
    def _simple_mdp_spec(self, base_cost: float = 300.0) -> dict:
        return {
            "name": "i82 Breach Ring 2-Target Test",
            "base": "Breach Ring",
            "ilvl": 82,
            "base_cost": base_cost,
            "buy_price": 2000.0,
            "start_rarity": "magic",
            "start_hits": [0],
            "targets": [
                {"label": "T1-2 Flat Lightning", "side": "prefix", "families": ["ltng_att"], "max_tier": 2},
                {
                    "label": "T1-2 Res/AllRes",
                    "side": "suffix",
                    "families": ["all_res", "fire_res", "cold_res", "ltng_res"],
                    "max_tier": 2,
                },
            ],
            "allow_essences": [],
            "allow_catalysts": False,
            "allow_desecrate": False,
            "allow_annul": False,
            "allow_omen_of_light": False,
        }

    def test_mdp_3_to_1_monotonic_improvement_and_corrupted_guard(self):
        spec = self._simple_mdp_spec(base_cost=300.0)
        base = solve_mdp(spec, self.pool, self.prices, mc_rollouts=5000, seed=42)
        base_explicit = solve_mdp(
            spec, self.pool, self.prices, mc_rollouts=5000, seed=42,
            recycle_3_to_1=False, bailout_value=0.0,
        )
        # Backwards compatibility: default flags produce bit-exact identical results
        self.assertEqual(base["expected_cost_ex"], base_explicit["expected_cost_ex"])
        self.assertEqual(base["mc_mean_ex"], base_explicit["mc_mean_ex"])
        self.assertEqual(base["mc_p50_ex"], base_explicit["mc_p50_ex"])
        self.assertEqual(base["policy"], base_explicit["policy"])

        # Enabling 3-to-1 strictly lowers expected cost V* (higher EV)
        rec = solve_mdp(spec, self.pool, self.prices, mc_rollouts=5000, seed=42, recycle_3_to_1=True)
        self.assertAlmostEqual(rec["effective_restart_cost_ex"], 200.0, places=9)
        self.assertLess(rec["expected_cost_ex"], base["expected_cost_ex"])
        # Rollout mean matches analytical V*
        rel_err = abs(rec["mc_mean_ex"] - rec["expected_cost_ex"]) / rec["expected_cost_ex"]
        self.assertLess(rel_err, 0.05)

        # Corrupted bricks CANNOT use 3-to-1: identical to baseline!
        corr = solve_mdp(
            spec, self.pool, self.prices, mc_rollouts=5000, seed=42,
            recycle_3_to_1=True, corrupted=True,
        )
        self.assertEqual(corr["effective_restart_cost_ex"], 300.0)
        self.assertEqual(corr["expected_cost_ex"], base["expected_cost_ex"])

    def test_mdp_bailout_and_partial_hit_resale_monotonicity(self):
        spec = self._simple_mdp_spec(base_cost=300.0)
        v0 = solve_mdp(spec, self.pool, self.prices, mc_rollouts=0, bailout_value=0.0)["expected_cost_ex"]
        v50 = solve_mdp(spec, self.pool, self.prices, mc_rollouts=0, bailout_value=50.0)["expected_cost_ex"]
        v150 = solve_mdp(spec, self.pool, self.prices, mc_rollouts=0, bailout_value=150.0)["expected_cost_ex"]
        v250 = solve_mdp(spec, self.pool, self.prices, mc_rollouts=0, bailout_value=250.0)["expected_cost_ex"]
        self.assertGreater(v0, v50)
        self.assertGreater(v50, v150)
        self.assertGreater(v150, v250)

        # Combining 3-to-1 (100 ex salvage) with smaller bailout (50 ex) equals pure 3-to-1
        v_rec_only = solve_mdp(spec, self.pool, self.prices, mc_rollouts=0, recycle_3_to_1=True)["expected_cost_ex"]
        v_rec_50 = solve_mdp(
            spec, self.pool, self.prices, mc_rollouts=0, recycle_3_to_1=True, bailout_value=50.0
        )["expected_cost_ex"]
        self.assertAlmostEqual(v_rec_only, v_rec_50, places=9)

        # Larger bailout (150 ex > 100 ex salvage) beats 3-to-1
        v_rec_150 = solve_mdp(
            spec, self.pool, self.prices, mc_rollouts=0, recycle_3_to_1=True, bailout_value=150.0
        )["expected_cost_ex"]
        self.assertAlmostEqual(v_rec_150, v150, places=9)
        self.assertLess(v_rec_150, v_rec_only)

        # partial_hit_resale dict gives state-specific resale credit
        v_phr = solve_mdp(
            spec, self.pool, self.prices, mc_rollouts=4000, seed=7,
            partial_hit_resale={1: 120.0},
        )
        self.assertLess(v_phr["expected_cost_ex"], v0)
        rel_err = abs(v_phr["mc_mean_ex"] - v_phr["expected_cost_ex"]) / v_phr["expected_cost_ex"]
        self.assertLess(rel_err, 0.05)

        # Arbitrage guard: flat bailout_value > base_cost remains finite & rollouts complete cleanly
        v_huge = solve_mdp(spec, self.pool, self.prices, mc_rollouts=1000, seed=9, bailout_value=600.0)
        self.assertGreater(v_huge["expected_cost_ex"], 0.0)
        self.assertLess(v_huge["expected_cost_ex"], v250)
        rel_err_huge = abs(v_huge["mc_mean_ex"] - v_huge["expected_cost_ex"]) / v_huge["expected_cost_ex"]
        self.assertLess(rel_err_huge, 0.06)

    def test_markov_3_to_1_bailout_partial_hit_and_corrupted_guard(self):
        chain = load_json(os.path.join(ROOT, "chains", "attack_ring_markov.json"))
        base = evaluate_markov_recipe(chain)
        base_explicit = evaluate_markov_recipe(chain, recycle_3_to_1=False, bailout_value=0.0)
        self.assertEqual(base["expected_value"], base_explicit["expected_value"])
        self.assertEqual(base["expected_reward"], base_explicit["expected_reward"])
        self.assertEqual(base["expected_cost"], base_explicit["expected_cost"])

        p_brick = base["absorption_probabilities"]["BRICK"]
        # Base cost = 70 -> 3-to-1 salvage = 70/3 = 23.3333 > original BRICK value 15
        rec = evaluate_markov_recipe(chain, recycle_3_to_1=True)
        expected_brick_gain = p_brick * (70.0 / 3.0 - 15.0)
        self.assertAlmostEqual(
            rec["expected_value"] - base["expected_value"], expected_brick_gain, places=9
        )
        self.assertAlmostEqual(rec["effective_absorbing_values"]["BRICK"], 70.0 / 3.0, places=9)

        # Corrupted bricks are NOT eligible for 3-to-1 reforging
        corr = evaluate_markov_recipe(chain, recycle_3_to_1=True, corrupted=True)
        self.assertAlmostEqual(corr["expected_value"], base["expected_value"], places=12)
        self.assertEqual(corr["effective_absorbing_values"]["BRICK"], 15.0)

        # Per-state corrupted_states guard also blocks 3-to-1 on that brick state
        chain_corr_state = dict(chain, corrupted_states=["BRICK"])
        corr_state_res = evaluate_markov_recipe(chain_corr_state, recycle_3_to_1=True)
        self.assertAlmostEqual(corr_state_res["expected_value"], base["expected_value"], places=12)

        # Off-meta bailout raises EV by exact analytical delta
        bail = evaluate_markov_recipe(chain, bailout_value=55.0)
        self.assertAlmostEqual(
            bail["expected_value"] - base["expected_value"],
            p_brick * (55.0 - 15.0),
            places=9,
        )

        # Partial-hit resale dict raises MID_PREFIX value by exact analytical delta
        p_mid_p = base["absorption_probabilities"]["MID_PREFIX"]
        phr = evaluate_markov_recipe(chain, partial_hit_resale={"MID_PREFIX": 220.0})
        self.assertAlmostEqual(
            phr["expected_value"] - base["expected_value"],
            p_mid_p * (220.0 - 120.0),
            places=9,
        )

    def test_analytical_markov_vs_monte_carlo_convergence_with_recovery(self):
        """Analytical Markov and Monte Carlo simulate() agree under 3-to-1 & bailout recovery."""
        # Build a clean 1-step Greater Exalt (Suffix) craft on a 300 ex base
        # targeting T1-2 Fire/Cold/Lightning/All Resistance.
        it = Item("Breach Ring", 82, self.pool)
        it.rarity = "rare"
        dist = exact_add_distribution(it, side="suffix", grade="greater")
        p_win = sum(
            d["prob"]
            for d in dist
            if d["family"] in ("all_res", "fire_res", "cold_res", "ltng_res") and d["tier"] <= 2
        )
        p_brick = 1.0 - p_win
        base_cost = 300.0
        orb_cost = 10.0
        omen_cost = 4.0
        step_cost = orb_cost + omen_cost
        win_value = 900.0

        markov_chain = {
            "name": "Exact 1-Step Greater Exalt Suffix",
            "base_cost": base_cost,
            "transient_states": ["START"],
            "absorbing_states": ["WIN", "BRICK"],
            "start_state": "START",
            "policy": {
                "START": {
                    "action": "Greater Exalted Orb (Suffix)",
                    "cost": step_cost,
                    "outcomes": [
                        {"target": "WIN", "p": p_win},
                        {"target": "BRICK", "p": p_brick},
                    ],
                }
            },
            "value": {"WIN": win_value, "BRICK": 0.0},
        }

        with tempfile.TemporaryDirectory() as tmp:
            values_path = os.path.join(tmp, "values.json")
            recipe_path = os.path.join(tmp, "recipe.json")
            with open(values_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "rules": [
                            {"name": "WIN", "when": "t2_res >= 1", "floor": win_value, "patient": win_value},
                            {"name": "BRICK", "when": "True", "floor": 0, "patient": 0},
                        ]
                    },
                    f,
                )
            with open(recipe_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "name": "MC 1-Step Greater Exalt Suffix",
                        "pool": os.path.join(ROOT, "data", "ring_pool.json"),
                        "values": values_path,
                        "prices": {
                            "Greater Exalted Orb": orb_cost,
                            "Omen of Dextral Exaltation": omen_cost,
                            "Divine Orb": 120.0,
                        },
                        "start": {"base": "Breach Ring", "ilvl": 82, "rarity": "rare", "cost": base_cost},
                        "steps": [{"op": "exalt", "grade": "greater", "side": "suffix"}],
                    },
                    f,
                )

            cases = [
                ("baseline", False, 0.0, False),
                ("recycle_3_to_1", True, 0.0, False),
                ("corrupted_blocks_3_to_1", True, 0.0, True),
                ("bailout_only", False, 140.0, False),
                ("recycle_beats_small_bailout", True, 50.0, False),
                ("large_bailout_beats_recycle", True, 140.0, False),
            ]
            for label, rec_flag, bail_val, corr_flag in cases:
                mk = evaluate_markov_recipe(
                    markov_chain,
                    recycle_3_to_1=rec_flag,
                    bailout_value=bail_val,
                    corrupted=corr_flag,
                )
                mc = simulate(
                    recipe_path,
                    ROOT,
                    n=20000,
                    batch=1,
                    seed=123,
                    quiet=True,
                    recycle_3_to_1=rec_flag,
                    bailout_value=bail_val,
                    corrupted=corr_flag,
                )
                self.assertAlmostEqual(mc["cost"], mk["expected_cost"], places=6, msg=label)
                # Standard error on a 900 ex spread over n=20000 is <= ~3.2 ex -> 15 ex is >4.5 sigma
                self.assertLess(abs(mc["floor"] - mk["expected_reward"]), 15.0, msg=label)
                self.assertLess(abs(mc["ev_floor"] - mk["expected_value"]), 15.0, msg=label)

            # Verify start.corrupted=True inside recipe JSON also blocks 3-to-1 recycling
            corr_recipe_path = os.path.join(tmp, "recipe_corrupted.json")
            with open(corr_recipe_path, "w", encoding="utf-8") as f:
                json.dump(
                    {
                        "name": "MC Corrupted Base",
                        "pool": os.path.join(ROOT, "data", "ring_pool.json"),
                        "values": values_path,
                        "prices": {
                            "Greater Exalted Orb": orb_cost,
                            "Omen of Dextral Exaltation": omen_cost,
                            "Divine Orb": 120.0,
                        },
                        "start": {
                            "base": "Breach Ring",
                            "ilvl": 82,
                            "rarity": "rare",
                            "cost": base_cost,
                            "corrupted": True,
                        },
                        "steps": [{"op": "exalt", "grade": "greater", "side": "suffix"}],
                    },
                    f,
                )
            mc_corr = simulate(
                corr_recipe_path, ROOT, n=200, batch=1, seed=1, quiet=True, recycle_3_to_1=True
            )
            self.assertEqual(mc_corr["floor"], 0.0)
            self.assertEqual(mc_corr["recovery_rate_floor"], 0.0)

    def test_sim_and_stops_backwards_compatibility_and_cli_flags(self):
        recipe = os.path.join(ROOT, "recipes", "keyson_day3_attack_nolight.json")
        r_default = simulate(recipe, ROOT, n=500, batch=10, seed=7, quiet=True)
        r_explicit = simulate(
            recipe, ROOT, n=500, batch=10, seed=7, quiet=True,
            recycle_3_to_1=False, bailout_value=0.0,
        )
        self.assertEqual(r_default["cost"], r_explicit["cost"])
        self.assertEqual(r_default["floor"], r_explicit["floor"])
        self.assertEqual(r_default["patient"], r_explicit["patient"])
        self.assertEqual(r_default["ev_floor"], r_explicit["ev_floor"])
        self.assertEqual(r_default["ev_patient"], r_explicit["ev_patient"])

        # Enabling 3-to-1 on keyson (base 35 -> 11.67 > floor brick 5) improves floor EV
        r_rec = simulate(recipe, ROOT, n=500, batch=10, seed=7, quiet=True, recycle_3_to_1=True)
        self.assertGreater(r_rec["ev_floor"], r_default["ev_floor"])
        # Higher bailout (50 ex) improves BOTH floor and patient EV further
        r_bail = simulate(
            recipe, ROOT, n=500, batch=10, seed=7, quiet=True,
            recycle_3_to_1=True, bailout_value=50.0,
        )
        self.assertGreater(r_bail["ev_floor"], r_rec["ev_floor"])
        self.assertGreater(r_bail["ev_patient"], r_rec["ev_patient"])

        # analyze_funnel_stops backwards compatibility & recovery support
        st_default = analyze_funnel_stops(recipe, ROOT, n=500, seed=7)
        st_explicit = analyze_funnel_stops(
            recipe, ROOT, n=500, seed=7, recycle_3_to_1=False, bailout_value=0.0
        )
        self.assertEqual(st_default["gates"], st_explicit["gates"])
        st_bail = analyze_funnel_stops(recipe, ROOT, n=500, seed=7, bailout_value=100.0)
        self.assertGreaterEqual(
            st_bail["gates"][0]["continue_floor"], st_default["gates"][0]["continue_floor"]
        )

        # CLI flags smoke across solve, markov, run, compare, stops
        buf = io.StringIO()
        with redirect_stdout(buf):
            cli_main([
                "solve",
                os.path.join(ROOT, "targets", "mf_gold_ring_single.json"),
                "--rollouts", "500",
                "--seed", "42",
                "--recycle-3-to-1",
                "--bailout-value", "20",
            ])
            cli_main([
                "markov",
                os.path.join(ROOT, "chains", "attack_ring_markov.json"),
                "--recycle-3-to-1",
                "--bailout-value", "30",
            ])
            cli_main([
                "run",
                recipe,
                "--n", "300",
                "--batch", "10",
                "--seed", "42",
                "--recycle-3-to-1",
                "--bailout-value", "25",
            ])
            cli_main([
                "compare",
                recipe,
                "--n", "300",
                "--batch", "10",
                "--seed", "42",
                "--recycle-3-to-1",
                "--bailout-value", "25",
            ])
            cli_main([
                "stops",
                recipe,
                "--n", "300",
                "--seed", "42",
                "--recycle-3-to-1",
                "--bailout-value", "25",
            ])
        out = buf.getvalue()
        self.assertIn("3-to-1 Reforging Bench", out)
        self.assertIn("bailout", out)


if __name__ == "__main__":
    unittest.main()
