"""Comprehensive verification suite for poe2-craftsim.

Verifies:
- Exact PoE 2 (0.5.5) crafting mechanics (minimum mod-level family exemption,
  Craft-of-Exile catalyst gain/bias curves, floor-rounded catalyst scaling,
  combined Dextral + Catalysing + Greater Exalt, Omen of Light desecrated-only
  Annul, Breach Essence 40% cap + Chaos Whittling, Fracturing 1-in-3 unrevealed).
- Exact zero-noise Desecration 3-choice math vs. 20,000-trial Monte Carlo.
- Exact Bellman MDP solver V* vs. 8,000-trial policy rollout mean.
- All shipped recipes, targets, and CLI subcommands end-to-end.
"""
import glob
import io
import os
import random
import unittest
from contextlib import redirect_stdout

from poe2_craftsim.cli import main as cli_main
from poe2_craftsim.coe2 import Coe2Database, parse_coe2_json
from poe2_craftsim.exact import exact_add_distribution, exact_desecrate_hit_prob, solve_mdp
from poe2_craftsim.markov import analyze_funnel_stops, evaluate_markov_recipe, invert_matrix
from poe2_craftsim.model import (
    Item,
    Mod,
    Pool,
    Valuer,
    catalyst_factor,
    catalyst_gain,
    catalyst_scaled,
    load_json,
    parse_item_text,
)
from poe2_craftsim.ops import Crafter, _draw_desecrate_offer
from poe2_craftsim.sim import load_prices, simulate

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestCraftSimMechanics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pool = Pool(load_json(os.path.join(ROOT, "data", "ring_pool.json")))
        cls.prices = load_prices(ROOT, {})
        cls.valuer = Valuer(load_json(os.path.join(ROOT, "data", "values_attack_ring_day3.json")))

    def test_catalyst_formulas(self):
        self.assertAlmostEqual(catalyst_factor(0), 1.0)
        self.assertAlmostEqual(catalyst_factor(20), 5.0)
        self.assertAlmostEqual(catalyst_factor(40), 7.4)
        self.assertEqual(catalyst_gain(82), 2)
        self.assertEqual(catalyst_scaled(100, 20, True), 120)
        self.assertEqual(catalyst_scaled(3, 33, True), 3)
        self.assertEqual(catalyst_scaled(3, 34, True), 4)
        self.assertEqual(catalyst_scaled(100, 40, False), 100)

    def test_min_ilvl_family_exemption(self):
        it = Item("Gold Ring", 82, self.pool)
        it.rarity = "rare"
        cands = it.candidates("suffix", min_ilvl=50, family_exemption=True)
        fams = {f["family"] for f, _, _ in cands}
        self.assertIn("all_attr", fams)
        self.assertIn("light_radius", fams)
        self.assertEqual([t[0] for f, t, _ in cands if f["family"] == "all_attr"], [1])

    def test_all_res_gets_elemental_catalyst_boost(self):
        it = Item("Gold Ring", 82, self.pool)
        it.rarity = "rare"
        dist_plain = exact_add_distribution(it, side="suffix", grade="greater")
        dist_cat = exact_add_distribution(it, side="suffix", grade="greater", bias_tag="lightning", quality=20)
        p_all_plain = sum(d["prob"] for d in dist_plain if d["family"] == "all_res")
        p_all_cat = sum(d["prob"] for d in dist_cat if d["family"] == "all_res")
        self.assertGreater(p_all_cat, p_all_plain * 2.5)
        self.assertAlmostEqual(sum(d["prob"] for d in dist_cat), 1.0, places=10)

    def test_combined_catalysed_dextral_greater_exalt(self):
        recipe = {
            "start": {
                "base": "Gold Ring", "ilvl": 82, "cost": 0, "rarity": "rare",
                "mods": [
                    {"family": "ltng_att", "tiers": [1]},
                    {"family": "fire_res", "tiers": [1]},
                    {"family": "rarity_s", "tiers": [1]},
                ],
            },
            "steps": [
                {"op": "catalyst", "name": "Esh's Catalyst", "tag": "lightning", "until_cap": True},
                {"op": "exalt", "grade": "greater", "side": "suffix", "catalyse": True},
            ],
        }
        cr = Crafter(recipe, self.pool, self.valuer, self.prices, rng=random.Random(7))
        it = cr.craft()
        self.assertEqual(len(it.side("suffix")), 3)
        self.assertEqual(len(it.side("prefix")), 1)
        self.assertEqual(it.quality, 0)
        self.assertIsNone(it.quality_tag)
        expected_cost = (
            10 * self.prices["Esh's Catalyst"]
            + self.prices["Greater Exalted Orb"]
            + self.prices["Omen of Dextral Exaltation"]
            + self.prices["Omen of Catalysing Exaltation"]
        )
        self.assertAlmostEqual(it.cost, expected_cost, places=4)

    def test_exact_desecrate_matches_monte_carlo(self):
        it = Item("Gold Ring", 82, self.pool)
        it.rarity = "rare"
        ulaman = it.desecrated_candidates("suffix", poolname="ulaman", include_normal=False)
        self.assertAlmostEqual(exact_desecrate_hit_prob(ulaman, lambda e: e["family"] == "hyb_ltng_chaos", 3, 0), 0.75, places=10)
        self.assertAlmostEqual(exact_desecrate_hit_prob(ulaman, lambda e: e["family"] == "hyb_ltng_chaos", 3, 1), 0.9375, places=10)

        it.mods.append(Mod("ltng_att", "prefix", 1, 75, 45, "Adds #", ["attack", "lightning"]))
        entries = it.desecrated_candidates("prefix", poolname=None, include_normal=True)
        is_hit = lambda e: e["family"] in ("phys_att", "cold_att", "fire_att") and e["tier"] <= 2
        p_exact = exact_desecrate_hit_prob(entries, is_hit, k=3, echoes=0)
        rng = random.Random(123)
        trials = 20000
        hits = sum(1 for _ in range(trials) if any(is_hit(o) for o in _draw_desecrate_offer(entries, k=3, rng=rng)))
        self.assertAlmostEqual(p_exact, hits / trials, delta=0.015)

    def test_omen_of_light_annuls_only_desecrated(self):
        recipe = {
            "start": {
                "base": "Gold Ring", "ilvl": 82, "cost": 0, "rarity": "rare",
                "mods": [
                    {"family": "ltng_att", "tiers": [1]},
                    {"family": "phys_att", "tiers": [1]},
                    {"family": "fire_res", "tiers": [1]},
                    {"family": "rarity_s", "tiers": [1]},
                    {"family": "all_res", "tiers": [1]},
                ],
            },
            "steps": [
                {"op": "desecrate", "bone": "Preserved Collarbone", "side": "prefix", "include_normal": True,
                 "prefer": [{"family": "cold_att", "max_tier": 1}], "echoes": 0, "light_retries": 0},
                {"op": "annul", "desecrated_only": True},
            ],
        }
        cr = Crafter(recipe, self.pool, self.valuer, self.prices, rng=random.Random(9))
        it = cr.craft()
        self.assertFalse(it.has_desecrated())
        self.assertEqual(len(it.mods), 5)

    def test_breach_essence_40_quality_and_whittle(self):
        recipe = {
            "start": {
                "base": "Gold Ring", "ilvl": 82, "cost": 0, "rarity": "rare",
                "mods": [
                    {"family": "ltng_att", "tiers": [1], "fractured": True},
                    {"family": "cold_att", "tiers": [1]},
                    {"family": "fire_res", "tiers": [1]},
                ],
            },
            "steps": [
                {"op": "essence", "name": "Essence of the Breach", "remove_side": "suffix"},
                {"op": "catalyst", "name": "Reaver Catalyst", "tag": "attack", "until_cap": True},
                {"op": "whittle"},
            ],
        }
        cr = Crafter(recipe, self.pool, self.valuer, self.prices, rng=random.Random(11))
        it = cr.craft()
        self.assertNotIn("breach_max_quality", it.families())
        self.assertEqual(it.quality, 40)
        self.assertEqual(it.quality_tag, "attack")

    def test_fracture_unrevealed_one_in_three(self):
        recipe = {
            "start": {
                "base": "Gold Ring", "ilvl": 82, "cost": 0, "rarity": "rare",
                "mods": [
                    {"family": "ltng_att", "tiers": [1]},
                    {"family": "fire_res", "tiers": [1]},
                    {"family": "rarity_s", "tiers": [1]},
                ],
            },
            "steps": [
                {"op": "desecrate", "bone": "Preserved Collarbone", "side": "prefix", "unrevealed_only": True},
                {"op": "fracture"},
            ],
        }
        for seed in range(30):
            cr = Crafter(recipe, self.pool, self.valuer, self.prices, rng=random.Random(seed))
            it = cr.craft()
            frac = [m for m in it.mods if m.fractured]
            self.assertEqual(len(frac), 1)
            self.assertFalse(frac[0].unrevealed)

    def test_dusk_ring_4p_2s_slots(self):
        it = Item("Dusk Ring", 82, self.pool)
        it.rarity = "rare"
        self.assertEqual(it.max_affixes(), (4, 2))

    def test_parse_item_text(self):
        txt = (
            "Rarity: Rare\nDread Band\nGold Ring\n--------\n"
            "Quality (Attack Modifiers): +20%\nItem Level: 82\n--------\n"
            "15% increased Rarity of Items found (implicit)\n--------\n"
            "Adds 4 to 66 Lightning Damage to Attacks (fractured)\n"
            "+34% to Fire Resistance\n"
            "17% increased Rarity of Items found (crafted)\n"
        )
        it = parse_item_text(txt, self.pool)
        self.assertEqual(it.base, "Gold Ring")
        self.assertEqual(it.ilvl, 82)
        self.assertEqual(it.quality, 20)
        self.assertEqual(it.quality_tag, "attack")
        self.assertEqual(it.families(), {"ltng_att", "fire_res", "rarity_s"})
        self.assertTrue(any(m.fractured and m.family == "ltng_att" for m in it.mods))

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

    def test_markov_absorbing_chain_and_stop_counterfactuals(self):
        # Closed-form check: retry-until-hit with p=0.25, cost=10 -> expected visits=4, cost=40
        retry = {
            "name": "Geometric Retry",
            "transient_states": ["A"],
            "absorbing_states": ["WIN"],
            "start_state": "A",
            "base_cost": 5,
            "policy": {
                "A": {
                    "action": "Roll",
                    "cost": 10,
                    "outcomes": [{"target": "WIN", "p": 0.25}, {"target": "A", "p": 0.75}],
                }
            },
            "value": {"WIN": 100},
            "stop_value": {"A": 70},
        }
        res = evaluate_markov_recipe(retry)
        self.assertAlmostEqual(res["expected_visits"]["A"], 4.0, places=10)
        self.assertAlmostEqual(res["expected_cost"], 45.0, places=10)
        self.assertAlmostEqual(res["expected_value"], 55.0, places=10)
        # Continuing EV at A is 100 - 40 = 60, whereas stopping yields 70 -> STOP & SELL (+10)
        cf = res["stop_counterfactuals"][0]
        self.assertEqual(cf["recommendation"], "STOP & SELL")
        self.assertAlmostEqual(cf["local_delta"], 10.0, places=10)
        self.assertAlmostEqual(cf["global_delta"], 10.0, places=10)

        # Shipped chain JSON
        chain = load_json(os.path.join(ROOT, "chains", "attack_ring_markov.json"))
        cres = evaluate_markov_recipe(chain)
        self.assertAlmostEqual(sum(cres["absorption_probabilities"].values()), 1.0, places=10)
        self.assertEqual(len(cres["stop_counterfactuals"]), 2)

        # Matrix inverse sanity check
        inv = invert_matrix([[4.0, 7.0], [2.0, 6.0]])
        self.assertAlmostEqual(inv[0][0], 0.6, places=10)
        self.assertAlmostEqual(inv[0][1], -0.7, places=10)

    def test_funnel_stops_analysis(self):
        res = analyze_funnel_stops(
            os.path.join(ROOT, "recipes", "keyson_day3_prefix_first.json"),
            ROOT, n=1500, seed=42,
        )
        self.assertEqual(len(res["gates"]), 2)
        self.assertEqual(res["gates"][0]["gate"], "gate1_prefix")
        self.assertEqual(res["gates"][1]["gate"], "gate2_suffix")

    def test_coe2_wrapper_and_slot_ingest(self):
        synthetic = 'poecd={"bases":{"seq":[{"id_base":"2","name_base":"Amulet"}]},"bitems":{"seq":[{"id_bitem":"23","id_base":"2","name_bitem":"Solar Amulet"}]},"modifiers":{"seq":[{"id_modifier":"101","affix":"prefix","modgroup":"IncreasedLife","name_modifier":"+# to maximum Life","mtypes":"|1|"},{"id_modifier":"102","affix":"suffix","modgroup":"AllRes","name_modifier":"+#% to all Elemental Resistances","mtypes":"|2|"}]},"mtypes":{"seq":[{"id_mtype":"1","name_mtype":"Life"},{"id_mtype":"2","name_mtype":"Resistance"}]},"modbases":{"101":["2"],"102":["2"]},"tiers":{"101":{"2":[{"ilvl":"1","weighting":"1000","nvalues":"[[10,19]]"},{"ilvl":"54","weighting":"1000","nvalues":"[[100,119]]"}]},"102":{"2":[{"ilvl":"68","weighting":"500","nvalues":"[[15,16]]"}]}}};'
        data = parse_coe2_json(synthetic)
        db = Coe2Database(data)
        pool_dict = db.export_slot_pool("Solar Amulet", max_ilvl=82)
        self.assertEqual(len(pool_dict["prefixes"]), 1)
        self.assertEqual(len(pool_dict["suffixes"]), 1)
        self.assertEqual(pool_dict["prefixes"][0]["tiers"][-1], [1, 54, 100, 119, 1000])
        self.assertIn("Solar Amulet", pool_dict["bases"])
        # Exported pool must plug straight into Pool + Item
        p = Pool(pool_dict)
        it = Item("Solar Amulet", 82, p)
        it.rarity = "rare"
        self.assertEqual(len(it.candidates("prefix")), 2)


if __name__ == "__main__":
    unittest.main()
