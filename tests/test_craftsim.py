"""Comprehensive verification suite for poe2-craftsim.

Verifies:
- Exact PoE 2 (1.0) crafting mechanics (minimum mod-level family exemption,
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
from poe2_craftsim.exact import (
    compare_next_actions,
    compute_block_summary,
    confidence_tries,
    exact_add_distribution,
    exact_desecrate_hit_prob,
    exact_double_exalt_hit_prob,
    find_ilvl_sweetspot,
    solve_mdp,
)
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

    def test_breach_essence_self_fracture_40_60_quality_and_guards(self):
        """PoE 2 1.0 / 1.0.1: Essence of the Breach adds {Fractured, Crafted} +20% Max Quality (i72),
        blocks application to already-fractured items, cannot be whittled off, and unlocks 40%/60% quality."""
        # 1. Clean unfractured Gold Ring -> 40% quality; Breach Essence is Fractured & survives Whittling
        recipe_clean = {
            "start": {
                "base": "Gold Ring", "ilvl": 82, "cost": 0, "rarity": "rare",
                "mods": [
                    {"family": "ltng_att", "tiers": [1]},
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
        cr = Crafter(recipe_clean, self.pool, self.valuer, self.prices, rng=random.Random(11))
        it = cr.craft()
        self.assertIn("breach_max_quality", it.families())
        breach_mod = next(m for m in it.mods if m.family == "breach_max_quality")
        self.assertTrue(breach_mod.fractured)
        self.assertTrue(breach_mod.crafted)
        self.assertEqual(breach_mod.ilvl, 72)
        self.assertEqual(it.max_quality, 40)
        self.assertEqual(it.quality, 40)
        self.assertEqual(it.quality_tag, "attack")
        # Subsequent Forgemark / Bloodvial / Fracturing Orb blocked because item is now Fractured!
        self.assertFalse(cr.op_forgemark(it, {"name": "Auric Gold"}))
        self.assertFalse(cr.op_bloodvial(it, {"name": "Bloodvial of Rithva"}))
        self.assertFalse(cr.op_fracture(it, {}))

        # 2. Already-fractured ring rejects Essence of the Breach (0 cost charged)
        it_frac = Item("Gold Ring", 82, self.pool)
        it_frac.rarity = "rare"
        it_frac.mods.append(Mod("ltng_att", "prefix", 1, 75, 35, "Ltng", fractured=True))
        it_frac.mods.append(Mod("fire_res", "suffix", 1, 82, 42, "Fire"))
        self.assertFalse(cr.op_essence(it_frac, {"name": "Essence of the Breach", "remove_side": "suffix"}))
        self.assertEqual(it_frac.cost, 0.0)

        # 3. Breach Ring (40% base) + Essence of the Breach -> 60% max quality
        it_br = Item("Breach Ring", 82, self.pool)
        it_br.rarity = "rare"
        it_br.mods.append(Mod("fire_res", "suffix", 1, 82, 42, "Fire"))
        self.assertTrue(cr.op_essence(it_br, {"name": "Essence of the Breach", "remove_side": "suffix"}))
        self.assertEqual(it_br.max_quality, 60)

    def test_fracture_requires_four_fracturable_non_desecrated_mods(self):
        """PoE 2 1.0 Fracturing Orb requires >= 4 fracturable (non-desecrated, non-unrevealed) mods."""
        # 1. 3 regular mods + 1 unrevealed desecrated mod -> ONLY 3 fracturable mods -> BLOCKED (0 fracture cost)
        recipe_3_unrev = {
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
        cr_unrev = Crafter(recipe_3_unrev, self.pool, self.valuer, self.prices, rng=random.Random(1))
        it_unrev = cr_unrev.craft()
        self.assertEqual([m for m in it_unrev.mods if m.fractured], [])
        self.assertAlmostEqual(it_unrev.cost, self.prices["Preserved Collarbone"], places=4)

        # 2. 3 regular mods + 1 revealed desecrated mod -> STILL only 3 fracturable mods -> BLOCKED
        it_3_rev = Item("Gold Ring", 82, self.pool)
        it_3_rev.rarity = "rare"
        for fam, side in (("ltng_att", "prefix"), ("fire_res", "suffix"), ("rarity_s", "suffix")):
            it_3_rev.mods.append(Mod(fam, side, 1, 75, 30, fam))
        it_3_rev.mods.append(Mod("cold_res", "suffix", 1, 75, 35, "Cold Res", desecrated=True))
        cr_rev = Crafter({"start": {"base": "Gold Ring", "ilvl": 82}}, self.pool, self.valuer, self.prices, rng=random.Random(2))
        self.assertFalse(cr_rev.op_fracture(it_3_rev, {}))
        self.assertEqual(it_3_rev.cost, 0.0)

        # 3. 4 regular mods + 1 desecrated mod -> SUCCEEDS and NEVER fractures the desecrated mod
        for unrev in (True, False):
            for seed in range(25):
                it_4 = Item("Gold Ring", 82, self.pool)
                it_4.rarity = "rare"
                for fam, side in (("ltng_att", "prefix"), ("life", "prefix"), ("fire_res", "suffix"), ("rarity_s", "suffix")):
                    it_4.mods.append(Mod(fam, side, 1, 75, 30, fam))
                it_4.mods.append(
                    Mod("__unrevealed__" if unrev else "cold_res", "suffix", 0 if unrev else 1, 1 if unrev else 75, 0 if unrev else 35, "Desec", desecrated=True, unrevealed=unrev)
                )
                cr4 = Crafter({"start": {"base": "Gold Ring", "ilvl": 82}}, self.pool, self.valuer, self.prices, rng=random.Random(seed))
                self.assertTrue(cr4.op_fracture(it_4, {}))
                frac = [m for m in it_4.mods if m.fractured]
                self.assertEqual(len(frac), 1)
                self.assertFalse(frac[0].desecrated)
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

    def test_confidence_tries_closed_form(self):
        # Zero probability
        z = confidence_tries(0.0, step_cost=10.0)
        self.assertIsNone(z["tries_mean"])
        self.assertIsNone(z["tries_63"])
        self.assertIsNone(z["cost_90_ex"])

        # Certain hit
        one = confidence_tries(1.0, step_cost=7.5)
        self.assertEqual(one["tries_mean"], 1.0)
        self.assertEqual(one["tries_63"], 1)
        self.assertEqual(one["tries_80"], 1)
        self.assertEqual(one["tries_90"], 1)
        self.assertAlmostEqual(one["cost_90_ex"], 7.5)

        # Standard p = 0.1 -> ln(0.37)/ln(0.9)=9.43->10, ln(0.2)/ln(0.9)=15.28->16, ln(0.1)/ln(0.9)=21.85->22
        c10 = confidence_tries(0.10, step_cost=5.0)
        self.assertAlmostEqual(c10["tries_mean"], 10.0)
        self.assertEqual(c10["tries_63"], 10)
        self.assertEqual(c10["tries_80"], 16)
        self.assertEqual(c10["tries_90"], 22)
        self.assertAlmostEqual(c10["cost_63_ex"], 50.0)
        self.assertAlmostEqual(c10["cost_80_ex"], 80.0)
        self.assertAlmostEqual(c10["cost_90_ex"], 110.0)

        # Exact boundary p = 0.63 -> 1 try achieves 63% confidence
        cb = confidence_tries(0.63, step_cost=2.0)
        self.assertEqual(cb["tries_63"], 1)
        self.assertEqual(cb["tries_80"], 2)

    def test_mod_blocking_exact_weights_and_gain(self):
        it = Item("Gold Ring", 82, self.pool)
        it.rarity = "rare"
        summary = compute_block_summary(
            it, ["all_res"], max_tier=1, blocked_families=["light_radius", "life_regen"], side="suffix"
        )
        # Verify exact weight removed equals sum of rollable tier weights of blocked families
        expected_removed = 0.0
        for fam in self.pool["suffixes"]:
            if fam["family"] in ("light_radius", "life_regen"):
                expected_removed += sum(t[4] for t in fam["tiers"] if t[1] <= 82)
        self.assertAlmostEqual(summary["weight_removed"], expected_removed, places=6)
        self.assertAlmostEqual(
            summary["blocked_weight"], summary["unblocked_weight"] - expected_removed, places=6
        )
        expected_gain = (summary["unblocked_weight"] / summary["blocked_weight"] - 1.0) * 100.0
        self.assertAlmostEqual(summary["gain_pct"], expected_gain, places=6)
        self.assertGreater(summary["blocked_prob"], summary["unblocked_prob"])

        # compare_next_actions propagates blocking gain onto action rows
        rows = compare_next_actions(
            it, ["all_res"], max_tier=1, prices=self.prices, side="suffix",
            blocked_families=["light_radius", "life_regen"],
        )
        ex_row = next(r for r in rows if r["action"] == "Exalted Orb + Dextral")
        self.assertAlmostEqual(ex_row["prob"], summary["blocked_prob"], places=10)
        self.assertAlmostEqual(ex_row["unblocked_prob"], summary["unblocked_prob"], places=10)
        self.assertAlmostEqual(ex_row["gain_pct"], summary["gain_pct"], places=6)

    def test_side_split_50_50_weighting_and_mc_parity(self):
        it = Item("Gold Ring", 82, self.pool)
        it.rarity = "rare"
        dist_comb = exact_add_distribution(it, side=None, grade="normal", side_split=False)
        dist_split = exact_add_distribution(it, side=None, grade="normal", side_split=True)

        p_pref_comb = sum(d["prob"] for d in dist_comb if d["side"] == "prefix")
        p_pref_split = sum(d["prob"] for d in dist_split if d["side"] == "prefix")
        p_suff_split = sum(d["prob"] for d in dist_split if d["side"] == "suffix")

        # Combined prefix vs suffix weights are unequal on rings, while side_split enforces 50/50
        self.assertNotAlmostEqual(p_pref_comb, 0.5, places=2)
        self.assertAlmostEqual(p_pref_split, 0.5, places=10)
        self.assertAlmostEqual(p_suff_split, 0.5, places=10)

        # Monte Carlo roll(side_split=True) matches 50/50
        rng = random.Random(77)
        trials = 6000
        pref_rolls = 0
        for _ in range(trials):
            tmp = Item("Gold Ring", 82, self.pool)
            tmp.rarity = "rare"
            m = tmp.roll(side_split=True, rng=rng)
            if m and m.side == "prefix":
                pref_rolls += 1
        self.assertAlmostEqual(pref_rolls / trials, 0.5, delta=0.025)

        # When prefixes are full (3P/0S), side_split=True rolls 100% suffix
        for fam in ("life", "mana", "phys_att"):
            it.mods.append(Mod(fam, "prefix", 1, 70, 10, fam))
        dist_full_p = exact_add_distribution(it, side=None, grade="normal", side_split=True)
        self.assertAlmostEqual(sum(d["prob"] for d in dist_full_p if d["side"] == "suffix"), 1.0, places=10)

    def test_double_exalt_omen_exact_vs_monte_carlo(self):
        # 1. Exact analytical check on 1 open prefix + 1 open suffix (slot saturation!)
        # Synthetic 2-family prefix, 2-family suffix pool: every 2-mod roll MUST pick 1P + 1S -> exact P = 0.5
        synth_pool = Pool({
            "prefixes": [
                {"family": "p_hit", "text": "P Hit", "tags": [], "tiers": [[1, 1, 1, 1, 100]]},
                {"family": "p_miss", "text": "P Miss", "tags": [], "tiers": [[1, 1, 1, 1, 100]]},
            ],
            "suffixes": [
                {"family": "s_a", "text": "S A", "tags": [], "tiers": [[1, 1, 1, 1, 300]]},
                {"family": "s_b", "text": "S B", "tags": [], "tiers": [[1, 1, 1, 1, 300]]},
            ],
            "bases": {"Test Base": {"max_quality": 20, "max_prefix": 1, "max_suffix": 1}},
        })
        sit = Item("Test Base", 82, synth_pool)
        sit.rarity = "rare"
        for sp in (False, True):
            p = exact_double_exalt_hit_prob(
                sit, lambda d: d["family"] == "p_hit", side=None, side_split=sp
            )
            self.assertAlmostEqual(p, 0.5, places=10)

        # 2. Full ring suffix 2-mod exalt (without replacement) vs 15,000 Monte Carlo trials
        it = Item("Gold Ring", 82, self.pool)
        it.rarity = "rare"
        it.mods.append(Mod("fire_res", "suffix", 1, 75, 42, "Fire Res", ["fire", "resistance"]))
        is_hit = lambda d: d["family"] in ("all_res", "cold_res", "ltng_res") and d["tier"] <= 2
        p_exact = exact_double_exalt_hit_prob(it, is_hit, side="suffix", grade="greater")

        recipe = {
            "start": {
                "base": "Gold Ring", "ilvl": 82, "cost": 0, "rarity": "rare",
                "mods": [{"family": "fire_res", "tiers": [1]}],
            },
            "steps": [{"op": "exalt", "grade": "greater", "side": "suffix", "double": True}],
        }
        rng = random.Random(2026)
        trials = 15000
        hits = 0
        cr = Crafter(recipe, self.pool, None, self.prices, rng=rng)
        for _ in range(trials):
            res_it = cr.craft()
            if any(m.family in ("all_res", "cold_res", "ltng_res") and m.tier <= 2 for m in res_it.mods):
                hits += 1
        self.assertAlmostEqual(p_exact, hits / trials, delta=0.015)

        # 3. compare_next_actions includes Greater Exalt Omen when >= 2 slots open, omits when 1 slot open
        rows_2open = compare_next_actions(it, ["all_res", "cold_res"], 2, self.prices, side="suffix")
        self.assertTrue(any("Greater Exalt Omen" in r["action"] for r in rows_2open))
        it.mods.append(Mod("rarity_s", "suffix", 1, 65, 20, "Rarity", ["rarity"]))
        rows_1open = compare_next_actions(it, ["all_res", "cold_res"], 2, self.prices, side="suffix")
        self.assertFalse(any("Greater Exalt Omen" in r["action"] for r in rows_1open))

    def test_find_ilvl_sweetspot_and_dilution_traps(self):
        # 1. Synthetic pool with exact known dilution trap at ilvl 75
        synth_pool = Pool({
            "prefixes": [
                {"family": "target_p", "text": "Target", "tags": [], "tiers": [[1, 60, 1, 1, 1000]]},
                {"family": "early_junk", "text": "Early Junk", "tags": [], "tiers": [[1, 1, 1, 1, 1000]]},
                {"family": "heavy_trap", "text": "Heavy Brick", "tags": [], "tiers": [[1, 75, 1, 1, 2000]]},
            ],
            "suffixes": [],
            "bases": {"Test Base": {"max_quality": 20}},
        })
        res = find_ilvl_sweetspot(synth_pool, ["target_p"], max_tier=1, side="prefix", max_ilvl=84)
        self.assertEqual(res["unlock_ilvl"], 60)
        self.assertEqual(res["optimal_ilvl"], 60)
        self.assertAlmostEqual(res["optimal_hit_prob"], 0.5, places=10)
        self.assertAlmostEqual(res["ilvl82_hit_prob"], 0.25, places=10)
        self.assertAlmostEqual(res["gain_vs_ilvl82_pct"], 100.0, places=6)
        self.assertEqual(len(res["dilution_traps"]), 1)
        self.assertEqual(res["dilution_traps"][0]["family"], "heavy_trap")
        self.assertEqual(res["dilution_traps"][0]["unlock_ilvl"], 75)
        self.assertAlmostEqual(res["dilution_traps"][0]["avoided_weight"], 2000.0)

        # Unreachable target raises ValueError
        with self.assertRaises(ValueError):
            find_ilvl_sweetspot(synth_pool, ["target_p"], max_tier=1, side="prefix", max_ilvl=50)

        # 2. Real bundled ring_pool.json (all_res T1 unlocks at ilvl 68, before ilvl 75-82 dilution tiers)
        real_res = find_ilvl_sweetspot(self.pool, ["all_res"], max_tier=1, side="suffix", max_ilvl=84)
        self.assertLess(real_res["optimal_ilvl"], 82)
        self.assertGreater(real_res["gain_vs_ilvl82_pct"], 0.0)
        self.assertGreater(len(real_res["dilution_traps"]), 0)
        # Sorted descending by avoided_weight
        wts = [tr["avoided_weight"] for tr in real_res["dilution_traps"]]
        self.assertEqual(wts, sorted(wts, reverse=True))

    def test_patch_05_op_alchemy_and_legacy_homogenise_warning(self):
        # 1. Normal -> 4-mod Rare
        r_norm = {
            "start": {"base": "Gold Ring", "ilvl": 82, "cost": 0, "rarity": "normal"},
            "steps": [{"op": "alchemy"}],
        }
        it_n = Crafter(r_norm, self.pool, None, self.prices, rng=random.Random(1)).craft()
        self.assertEqual(it_n.rarity, "rare")
        self.assertEqual(it_n.nmods(), 4)

        # 2. Sinistral Alchemy -> 3P / 1S; Dextral Alchemy -> 1P / 3S
        r_sin = {
            "start": {"base": "Gold Ring", "ilvl": 82, "cost": 0, "rarity": "normal"},
            "steps": [{"op": "alchemy", "side": "prefix"}],
        }
        it_s = Crafter(r_sin, self.pool, None, self.prices, rng=random.Random(2)).craft()
        self.assertEqual(len(it_s.side("prefix")), 3)
        self.assertEqual(len(it_s.side("suffix")), 1)

        # 3. Patch 0.5 Magic -> wipe non-fractured & reforge to 4-mod Rare (preserving fractured)
        r_mag = {
            "start": {
                "base": "Gold Ring", "ilvl": 82, "cost": 0, "rarity": "magic",
                "mods": [
                    {"family": "ltng_att", "tiers": [1], "fractured": True},
                    {"family": "light_radius", "tiers": [1]},
                ],
            },
            "steps": [{"op": "alchemy"}],
        }
        it_m = Crafter(r_mag, self.pool, None, self.prices, rng=random.Random(3)).craft()
        self.assertEqual(it_m.rarity, "rare")
        self.assertEqual(it_m.nmods(), 4)
        self.assertTrue(any(m.family == "ltng_att" and m.fractured for m in it_m.mods))

        # 4. Rare -> no-op (returns False, no cost charged)
        r_rare = {
            "start": {
                "base": "Gold Ring", "ilvl": 82, "cost": 0, "rarity": "rare",
                "mods": [{"family": "life", "tiers": [1]}],
            },
            "steps": [{"op": "alchemy"}],
        }
        it_r = Crafter(r_rare, self.pool, None, self.prices, rng=random.Random(4)).craft()
        self.assertEqual(it_r.nmods(), 1)
        self.assertEqual(it_r.cost, 0.0)

        # 5. Legacy homogenise=True emits UserWarning in op_regal, op_exalt, and exact_add_distribution
        r_hom = {
            "start": {
                "base": "Gold Ring", "ilvl": 82, "cost": 0, "rarity": "magic",
                "mods": [{"family": "fire_res", "tiers": [1]}],
            },
            "steps": [
                {"op": "regal", "homogenise": True},
                {"op": "exalt", "homogenise": True},
            ],
        }
        with self.assertWarnsRegex(UserWarning, "Patch 0.4"):
            Crafter(r_hom, self.pool, None, self.prices, rng=random.Random(5)).craft()

        it_h = Item("Gold Ring", 82, self.pool)
        it_h.rarity = "rare"
        it_h.mods.append(Mod("fire_res", "suffix", 1, 75, 42, "Fire Res", ["fire", "resistance"]))
        with self.assertWarnsRegex(UserWarning, "Patch 0.4"):
            exact_add_distribution(it_h, side="suffix", homogenise=True)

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

    def test_poe2_1_0_flux_swap_and_guards(self):
        """Blazing/Void Flux preserve relative tier, pay flux cost, and respect fractured & duplicate guards."""
        import random
        from poe2_craftsim import Crafter, Item, Mod, Pool

        pool = Pool(load_json(os.path.join(ROOT, "data", "ring_pool.json")))
        prices = {"Blazing Flux": 10.5, "Void Flux": 17.3, "Exalted Orb": 1.0}
        crafter = Crafter({"start": {"base": "Prismatic Ring", "ilvl": 82}}, pool, None, prices, rng=random.Random(42))

        # 1. Cold Res T1 -> Blazing Flux -> Fire Res T1
        it = Item("Prismatic Ring", 82, pool)
        it.rarity = "rare"
        crafter.add_specified(it, {"family": "cold_res", "tiers": [1]})
        self.assertTrue(crafter.op_flux(it, {"name": "Blazing Flux"}))
        self.assertIn("fire_res", it.families())
        self.assertNotIn("cold_res", it.families())
        self.assertEqual(it.mods[0].tier, 1)
        self.assertAlmostEqual(it.cost, 10.5)

        # 2. Fire Res T1 -> Void Flux -> Chaos Res T1
        self.assertTrue(crafter.op_flux(it, {"name": "Void Flux"}))
        self.assertIn("chaos_res", it.families())
        self.assertEqual(it.mods[0].tier, 1)
        self.assertAlmostEqual(it.cost, 27.8)

        # 3. Duplicate guard: Void Flux fails if item already has chaos_res
        crafter.add_specified(it, {"family": "ltng_res", "tiers": [2]})
        self.assertFalse(crafter.op_flux(it, {"name": "Void Flux"}))

        # 4. Fractured guard: cannot flux a fractured resist
        it_frac = Item("Prismatic Ring", 82, pool)
        it_frac.rarity = "rare"
        crafter.add_specified(it_frac, {"family": "cold_res", "tiers": [1], "fractured": True})
        self.assertFalse(crafter.op_flux(it_frac, {"name": "Blazing Flux"}))

    def test_poe2_1_0_omen_stacking_sinistral_plus_greater_exalt(self):
        """Sinistral + Greater Exaltation stack on 1 Greater Exalted Orb to add 2 min-ilvl-35 Prefixes."""
        import random
        from poe2_craftsim import Crafter, Item, Pool

        pool = Pool(load_json(os.path.join(ROOT, "data", "ring_pool.json")))
        prices = {
            "Greater Exalted Orb": 4.0,
            "Omen of Sinistral Exaltation": 5.0,
            "Omen of Greater Exaltation": 8.0,
        }
        crafter = Crafter({"start": {"base": "Prismatic Ring", "ilvl": 82}}, pool, None, prices, rng=random.Random(7))
        it = Item("Prismatic Ring", 82, pool)
        it.rarity = "rare"
        crafter.add_specified(it, {"family": "life", "tiers": [1]})
        crafter.add_specified(it, {"family": "fire_res", "tiers": [1]})
        self.assertTrue(crafter.op_greater_exalt(it, {"side": "prefix", "double": True}))
        self.assertEqual(len(it.side("prefix")), 3)
        self.assertEqual(len(it.side("suffix")), 1)
        self.assertAlmostEqual(it.cost, 17.0)

    def test_poe2db_slot_to_pool_adapter(self):
        """poe2db_slot_to_pool_dict handles em-dash ranges, gem-level splitting, desecrated schema, and Essences."""
        import random
        from poe2_craftsim import Crafter, Item, Pool, compare_next_actions, poe2db_slot_to_pool_dict

        sample = {
            "prefix": [
                {"family": "IncreasedLife", "tiers": [
                    {"ilvl": 82, "weight": 1000, "str": "+(120\u2014139) to maximum Life"},
                    {"ilvl": 64, "weight": 1000, "str": "+(100\u2014119) to maximum Life"},
                ]},
                {"family": "IncreaseSocketedGemLevel", "tiers": [
                    {"ilvl": 75, "weight": 50, "str": "+3 to Level of all Minion Skills"},
                    {"ilvl": 45, "weight": 150, "str": "+2 to Level of all Minion Skills"},
                    {"ilvl": 75, "weight": 50, "str": "+3 to Level of all Spell Skills"},
                    {"ilvl": 45, "weight": 150, "str": "+2 to Level of all Spell Skills"},
                ]},
            ],
            "suffix": [
                {"family": "FireResistance", "tiers": [
                    {"ilvl": 82, "weight": 1000, "str": "+(41\u201445)% to Fire Resistance"},
                ]},
                {"family": "ChaosResistance", "tiers": [
                    {"ilvl": 81, "weight": 500, "str": "+(20\u201423)% to Chaos Resistance"},
                ]},
            ],
            "desecrated_prefix": [
                {"family": "DesecratedLife", "ilvl": 65, "weight": 1000, "str": "+(50\u201465) to maximum Life"},
            ],
            "desecrated_suffix": [
                {"family": "DesecratedHybridRes", "ilvl": 65, "weight": 1000, "str": "+(13\u201417)% to Fire and Chaos Resistances"},
            ],
            "essence": [
                {"gen": "prefix", "name": "Greater Essence of the Body", "str": "+(100\u2014119) to maximum Life", "ilvl": 65},
                {"gen": "suffix", "name": "Greater Essence of Ruin", "str": "+(16\u201419)% to Chaos Resistance", "ilvl": 65},
                {"gen": "suffix", "name": "Perfect Essence of Ruin", "str": "+(20\u201423)% to Chaos Resistance", "ilvl": 75},
            ],
        }
        pool = Pool(poe2db_slot_to_pool_dict(sample, "Amulet"))
        # 1. Em-dash range preserved and tiers sorted ascending (tiers[-1] == T1, matching ring_pool.json & coe2.py)
        _, life_fam = pool.find_family("life")
        self.assertEqual(life_fam["tiers"][-1][0], 1)
        self.assertEqual(life_fam["tiers"][-1][2:4], [120, 139])
        self.assertEqual(life_fam["tiers"][0][0], 2)
        self.assertEqual(life_fam["tiers"][0][2:4], [100, 119])
        # 2. IncreaseSocketedGemLevel cleanly split into separate canonical families
        self.assertEqual(pool.find_family("gem_level_minion")[0], "prefix")
        self.assertEqual(pool.find_family("gem_level_spell")[0], "prefix")
        self.assertEqual(len(pool.find_family("gem_level_minion")[1]["tiers"]), 2)
        # 3. Essences resolve canonical family and ALL Essences (incl. Greater) stamp crafted=True (PoE2 1.0/1.0.1)
        self.assertEqual(pool.essences["Greater Essence of the Body"]["family"], "life")
        self.assertTrue(pool.essences["Greater Essence of the Body"]["crafted"])
        self.assertFalse(pool.essences["Greater Essence of the Body"]["replaces"])
        self.assertTrue(pool.essences["Perfect Essence of Ruin"]["replaces"])
        self.assertTrue(pool.essences["Perfect Essence of Ruin"]["crafted"])
        # 4. compare_next_actions & op_desecrate work end-to-end without AttributeError
        it = Item("Solar Amulet", 82, pool)
        it.rarity = "rare"
        rows = compare_next_actions(it, ["chaos_res"], 1, {"Exalted Orb": 1.0, "Preserved Collarbone": 20.0}, side="suffix")
        self.assertTrue(len(rows) > 0)
        crafter = Crafter({"start": {"base": "Solar Amulet", "ilvl": 82}}, pool, None, {"Preserved Collarbone": 20.0}, rng=random.Random(1))
        self.assertTrue(crafter.op_desecrate(it, {"side": "suffix", "bone": "Preserved Collarbone"}))

    def test_poe2_1_0_flux_edge_cases_and_expedition_prices(self):
        """op_flux blocks corrupted items, respects ilvl cap, and maps tier=0 Essence resists by value (no free T1)."""
        import random
        from poe2_craftsim import Crafter, Item, Mod, Pool, parse_item_text
        from poe2_craftsim.prices import CRAFT_TYPES

        self.assertIn("Expedition", CRAFT_TYPES)
        self.assertIn("Forgemarks", CRAFT_TYPES)

        pool = Pool(load_json(os.path.join(ROOT, "data", "ring_pool.json")))
        prices = {"Void Flux": 17.3}
        crafter = Crafter({"start": {"base": "Prismatic Ring", "ilvl": 82}}, pool, None, prices, rng=random.Random(9))

        # 1. Corrupted item parsed from clipboard text preserves explicit mods AND cannot be Fluxed
        corr = parse_item_text(
            "Rarity: Rare\nBrick Band\nPrismatic Ring\n--------\nItem Level: 82\n--------\n+42% to Fire Resistance\n--------\nCorrupted\n",
            pool,
        )
        self.assertTrue(corr.corrupted)
        self.assertEqual(len(corr.mods), 1)
        self.assertEqual(corr.mods[0].family, "fire_res")
        self.assertFalse(crafter.op_flux(corr, {"name": "Void Flux"}))

        # 2. Low-value tier=0 Essence Cold Res (+13%) must NOT upgrade to T1 Chaos Res!
        it_ess = Item("Prismatic Ring", 82, pool)
        it_ess.rarity = "rare"
        it_ess.mods.append(Mod("cold_res", "suffix", 0, 1, 13, "+#% to Cold Resistance", ["cold", "resistance"], crafted=False))
        self.assertTrue(crafter.op_flux(it_ess, {"name": "Void Flux"}))
        chaos_mod = it_ess.mods[0]
        self.assertEqual(chaos_mod.family, "chaos_res")
        self.assertGreater(chaos_mod.tier, 2)

        # 3. ilvl 50 item must NOT receive a Chaos Res tier requiring ilvl > 50
        it_low = Item("Prismatic Ring", 50, pool)
        it_low.rarity = "rare"
        crafter.add_specified(it_low, {"family": "fire_res", "tiers": [4]})
        self.assertTrue(crafter.op_flux(it_low, {"name": "Void Flux"}))
        self.assertLessEqual(it_low.mods[0].ilvl, 50)

    def test_parse_item_text_multi_slot_and_alt_copy(self):
        """parse_item_text recognizes Minion/ES/MS/Spirit/Intelligence mods and ignores Minion resists & Alt-copy implicits."""
        from poe2_craftsim import Pool, parse_item_text, poe2db_slot_to_pool_dict

        slot_data = {
            "prefix": [
                {"family": "LocalIncreasedEnergyShield", "tiers": [{"ilvl": 74, "str": "+(61—73) to maximum Energy Shield", "weight": 1000}]},
                {"family": "MovementVelocity", "tiers": [{"ilvl": 82, "str": "35% increased Movement Speed", "weight": 500}]},
            ],
            "suffix": [
                {"family": "IncreaseSocketedGemLevel", "tiers": [{"ilvl": 41, "str": "+2 to Level of all Minion Skills", "weight": 250}]},
                {"family": "Intelligence", "tiers": [{"ilvl": 74, "str": "+(34—36) to Intelligence", "weight": 1000}]},
                {"family": "FireResistance", "tiers": [{"ilvl": 74, "str": "+(41—45)% to Fire Resistance", "weight": 1000}]},
            ],
        }
        pool = Pool(poe2db_slot_to_pool_dict(slot_data, "Helmet (INT)"))
        txt = (
            "Item Class: Helmets\n"
            "Rarity: Rare\n"
            "Dread Crown\n"
            "Ancestral Tiara\n"
            "--------\n"
            "Item Level: 82\n"
            "--------\n"
            "{ Implicit Modifier — Fire }\n"
            "+20(15-25)% to Fire Resistance\n"
            "--------\n"
            "{ Prefix Modifier \"Scintillating\" (Tier: 1) }\n"
            "+68(61-73) to maximum Energy Shield\n"
            "{ Suffix Modifier \"of the Necromancer\" (Tier: 1) }\n"
            "+2(2-2) to Level of all Minion Skills\n"
            "{ Suffix Modifier \"of the Genius\" (Tier: 1) }\n"
            "+35(34-36) to Intelligence\n"
            "Minions have +30% to Fire Resistance\n"
        )
        it = parse_item_text(txt, pool, default_base="Helmet (INT)", default_ilvl=82)
        fams = {m.family for m in it.mods}
        self.assertIn("flat_es", fams)
        self.assertIn("gem_level_minion", fams)
        self.assertIn("intelligence", fams)
        self.assertNotIn("fire_res", fams)

    def test_exact_desecrate_zero_hit_and_slot_rules_and_alt_flags(self):
        """exact_desecrate_hit_prob returns exact 0.0 (no float residue); compare_next_actions enforces 1.0 slot Catalyst/Bone rules; Alt-copy propagates Fractured/Crafted."""
        from poe2_craftsim import (
            Item,
            Pool,
            compare_next_actions,
            exact_desecrate_hit_prob,
            parse_item_text,
            poe2db_slot_to_pool_dict,
        )

        # 1. Exact 0.0 when no hit family exists (never 2.55e-15 floating-point residue!)
        entries = [{"family": f"junk_{i}", "weight": 1000.0, "tier": 1} for i in range(12)]
        self.assertEqual(exact_desecrate_hit_prob(entries, lambda e: e["family"] == "missing", k=3, echoes=1), 0.0)

        # 2. Slot-aware rules: Armour/Focus/Boots/Belt never suggest Catalysts; Armour uses Rib (not Collarbone)
        armour_slot = {
            "prefix": [
                {"family": "LocalIncreasedEnergyShield", "tiers": [{"ilvl": 74, "str": "+(61—73) to maximum Energy Shield", "weight": 1000}]},
                {"family": "LocalIncreasedEnergyShieldPercent", "tiers": [{"ilvl": 74, "str": "(70—90)% increased Energy Shield", "weight": 1000}]},
                {"family": "BaseLocalDefencesAndMana", "tiers": [{"ilvl": 74, "str": "(25—35)% increased Energy Shield +(20—30) to maximum Mana", "weight": 1000}]},
                {"family": "IncreasedMana", "tiers": [{"ilvl": 74, "str": "+(50—70) to maximum Mana", "weight": 1000}]},
                {"family": "MovementVelocity", "tiers": [{"ilvl": 82, "str": "35% increased Movement Speed", "weight": 500}]},
            ],
            "suffix": [
                {"family": "IncreaseSocketedGemLevel", "tiers": [{"ilvl": 41, "str": "+2 to Level of all Minion Skills", "weight": 250}]},
                {"family": "FireResistance", "tiers": [{"ilvl": 74, "str": "+(41—45)% to Fire Resistance", "weight": 1000}]},
            ],
        }
        pool = Pool(poe2db_slot_to_pool_dict(armour_slot, "Helmet (INT)"))
        prices = {"Exalted Orb": 1.0, "Preserved Rib": 17.0, "Ancient Rib": 99.0, "Preserved Collarbone": 35.0}

        # Below-unlock ilvl=1 returns 0 actions (no trillion-Div ghost Desecration rows)
        it_low = Item("Helmet (INT)", 1, pool)
        it_low.rarity = "rare"
        self.assertEqual(compare_next_actions(it_low, ["gem_level_minion"], 1, prices, side="suffix"), [])

        # Armour slot uses Rib, NEVER Collarbone, and NEVER Catalysts
        it_boots = Item("Boots (INT)", 82, pool)
        it_boots.rarity = "rare"
        b_rows = compare_next_actions(it_boots, ["move_speed"], 1, prices, side="prefix")
        self.assertTrue(len(b_rows) > 0)
        self.assertFalse(any("Catalyst" in r["action"] for r in b_rows))
        self.assertFalse(any("Collarbone" in r["action"] for r in b_rows))
        self.assertTrue(any("Preserved Rib" in r["action"] for r in b_rows))

        # Belt: NO Catalysts, uses Collarbone
        it_belt = Item("Belt", 82, pool)
        it_belt.rarity = "rare"
        belt_rows = compare_next_actions(it_belt, ["fire_res"], 1, prices, side="suffix")
        self.assertFalse(any("Catalyst" in r["action"] for r in belt_rows))
        self.assertTrue(any("Preserved Collarbone" in r["action"] for r in belt_rows))

        # 3. Alt+Ctrl+C propagates Fractured & Crafted headers AND collapses hybrid %ES + Mana
        txt_alt = (
            "Item Class: Foci\n"
            "Rarity: Rare\n"
            "Vortex Spire\n"
            "Tasalian Focus\n"
            "--------\n"
            "Item Level: 79\n"
            "--------\n"
            "{ Fractured Prefix Modifier \"Scintillating\" (Tier: 1) }\n"
            "+70(61-73) to maximum Energy Shield\n"
            "{ Crafted Prefix Modifier \"Enhanced\" (Tier: 1) }\n"
            "75(70-90)% increased Energy Shield\n"
            "{ Prefix Modifier \"Hybrid\" (Tier: 1) }\n"
            "34(25-35)% increased Energy Shield\n"
            "+28(20-30) to maximum Mana\n"
        )
        parsed = parse_item_text(txt_alt, pool, default_base="Focus", default_ilvl=79)
        by_fam = {m.family: m for m in parsed.mods}
        self.assertTrue(by_fam["flat_es"].fractured)
        self.assertTrue(by_fam["inc_es"].crafted)
        self.assertIn("baselocaldefencesandmana", by_fam)
        self.assertEqual(len(parsed.side("prefix")), 3)

    def test_poe2_1_0_forgemark_bloodvial_and_dual_rarity_poe2db(self):
        """PoE2 1.0 Forgemark unblock+reveal, fractured/ilvl guards, Bloodvial suffix pool, and dual rarity_p/rarity_s."""
        import random
        from poe2_craftsim import Crafter, Item, Mod, Pool, poe2db_slot_to_pool_dict

        boots_slot = {
            "prefix": [
                {"family": "BaseLocalDefences", "tiers": [{"ilvl": 74, "str": "+(50—65) to maximum Energy Shield", "weight": 1000}]},
                {"family": "DefencesPercent", "tiers": [{"ilvl": 74, "str": "(70—90)% increased Energy Shield", "weight": 1000}]},
                {"family": "MovementVelocity", "tiers": [
                    {"ilvl": 82, "str": "35% increased Movement Speed", "weight": 1000},
                    {"ilvl": 20, "str": "20% increased Movement Speed", "weight": 1000},
                ]},
                {"family": "ItemFoundRarityIncreasePrefix", "tiers": [{"ilvl": 47, "str": "(16—19)% increased Rarity of Items found", "weight": 500}]},
            ],
            "suffix": [
                {"family": "ItemFoundRarityIncrease", "tiers": [{"ilvl": 40, "str": "(15—18)% increased Rarity of Items found", "weight": 500}]},
                {"family": "FireResistance", "tiers": [{"ilvl": 74, "str": "+(41—45)% to Fire Resistance", "weight": 1000}]},
                {"family": "ColdResistance", "tiers": [{"ilvl": 74, "str": "+(41—45)% to Cold Resistance", "weight": 1000}]},
            ],
            "bloodmark": [
                {"gen": "suffix", "ilvl": 65, "weight": 1, "str": "Cannot be Frozen"},
                {"gen": "suffix", "ilvl": 65, "weight": 1, "str": "Cannot be Chilled"},
            ],
        }
        pdict = poe2db_slot_to_pool_dict(boots_slot, "Boots (INT)")
        # Prefix & Suffix Rarity stay distinct (`rarity_p` vs `rarity_s`) so dual-rarity crafts work!
        self.assertIn("rarity_p", {f["family"] for f in pdict["prefixes"]})
        self.assertIn("rarity_s", {f["family"] for f in pdict["suffixes"]})
        self.assertEqual(len(pdict["bloodmarks"]), 2)

        pool = Pool(pdict)
        prices = {"Incurable Hide": 58.0, "Bloodvial of Eldra": 44.0, "Exalted Orb": 1.0}
        crafter = Crafter({"start": {"base": "Bound Sandals", "ilvl": 82}}, pool, None, prices, rng=random.Random(7))

        # 1. Unrevealed Forgemark removes bad MS (unblocking move_speed!) then reveals a Fractured min_ilvl=35 mod
        it = Item("Bound Sandals", 82, pool)
        it.rarity = "rare"
        it.mods.append(Mod("flat_es", "prefix", 1, 74, 60, "+# ES", ["defence"]))
        it.mods.append(Mod("inc_es", "prefix", 1, 74, 85, "#% inc ES", ["defence"]))
        it.mods.append(Mod("move_speed", "prefix", 2, 20, 20, "#% MS", ["speed"]))
        it.mods.append(Mod("fire_res", "suffix", 1, 74, 42, "Fire Res", ["fire"]))

        self.assertTrue(crafter.op_forgemark(it, {"name": "Incurable Hide", "target_family": "move_speed", "unrevealed_only": True}))
        self.assertNotIn("move_speed", it.families())
        self.assertTrue(any(m.family == "__forgemark__" and m.unrevealed for m in it.mods))
        self.assertTrue(crafter.op_reveal_forgemark(it, {}))
        self.assertFalse(any(m.family == "__forgemark__" for m in it.mods))
        frac_mods = [m for m in it.mods if m.fractured]
        self.assertEqual(len(frac_mods), 1)
        self.assertGreaterEqual(frac_mods[0].ilvl, 35)

        # 2. Already-fractured guard blocks a second Forgemark or Bloodvial
        self.assertFalse(crafter.op_forgemark(it, {"name": "Incurable Hide", "target_family": "fire_res"}))
        self.assertFalse(crafter.op_bloodvial(it, {"name": "Bloodvial of Eldra", "target_family": "fire_res"}))

        # 3. Bloodvial on clean ilvl 82 rare replaces suffix with Fractured Bloodmark; ilvl 60 blocked
        it_low = Item("Bound Sandals", 60, pool)
        it_low.rarity = "rare"
        it_low.mods.append(Mod("fire_res", "suffix", 1, 50, 30, "Fire Res", ["fire"]))
        self.assertFalse(crafter.op_bloodvial(it_low, {"name": "Bloodvial of Eldra", "target_family": "fire_res"}))

        it_ok = Item("Bound Sandals", 82, pool)
        it_ok.rarity = "rare"
        it_ok.mods.append(Mod("fire_res", "suffix", 1, 74, 42, "Fire Res", ["fire"]))
        self.assertTrue(crafter.op_bloodvial(it_ok, {"name": "Bloodvial of Eldra", "target_family": "fire_res"}))
        self.assertEqual(len([m for m in it_ok.mods if m.fractured and "bloodmark" in m.tags]), 1)

    def test_tier_order_consistency_and_representative_item(self):
        """T1 is consistently at tiers[-1] across ring_pool & poe2db pools, and _make_representative_item always picks T1 for hits and worst tier for junk regardless of input tier ordering."""
        from poe2_craftsim import Pool, TargetMod, poe2db_slot_to_pool_dict
        from poe2_craftsim.exact import _make_representative_item

        slot = {
            "prefix": [
                {"family": "IncreasedLife", "tiers": [
                    {"ilvl": 82, "weight": 1000, "str": "+(120\u2014139) to maximum Life"},
                    {"ilvl": 46, "weight": 1000, "str": "+(80\u201499) to maximum Life"},
                    {"ilvl": 1, "weight": 1000, "str": "+(10\u201419) to maximum Life"},
                ]},
                {"family": "IncreasedMana", "tiers": [
                    {"ilvl": 74, "weight": 1000, "str": "+(100\u2014119) to maximum Mana"},
                    {"ilvl": 1, "weight": 1000, "str": "+(10\u201419) to maximum Mana"},
                ]},
            ],
            "suffix": [
                {"family": "FireResistance", "tiers": [
                    {"ilvl": 82, "weight": 1000, "str": "+(41\u201445)% to Fire Resistance"},
                    {"ilvl": 1, "weight": 1000, "str": "+(6\u201411)% to Fire Resistance"},
                ]},
            ],
        }
        poe2db_pool = Pool(poe2db_slot_to_pool_dict(slot, "Ring"))
        _, life_fam = poe2db_pool.find_family("life")
        self.assertEqual([t[0] for t in life_fam["tiers"]], [3, 2, 1])
        self.assertEqual(life_fam["tiers"][-1], [1, 82, 120, 139, 1000])

        # Also test a deliberately descending (inverted) synthetic pool to verify _best_tier/_worst_tier order invariance
        desc_pool = Pool({
            "prefixes": [
                {"family": "life", "text": "+# to maximum Life", "tags": ["life"], "tiers": [
                    [1, 82, 120, 139, 1000],
                    [2, 46, 80, 99, 1000],
                    [3, 1, 10, 19, 1000],
                ]},
                {"family": "mana", "text": "+# to maximum Mana", "tags": ["mana"], "tiers": [
                    [1, 74, 100, 119, 1000],
                    [2, 1, 10, 19, 1000],
                ]},
            ],
            "suffixes": [
                {"family": "fire_res", "text": "+#% to Fire Resistance", "tags": ["fire"], "tiers": [
                    [1, 82, 41, 45, 1000],
                    [2, 1, 6, 11, 1000],
                ]},
            ],
        })

        targets = [TargetMod(label="T1 Life", side="prefix", families=("life",), max_tier=1)]
        for pool_obj in (self.pool, poe2db_pool, desc_pool):
            rep = _make_representative_item("Gold Ring", 82, pool_obj, targets, (2, 1, 1, 1, 0))
            life_mod = next(m for m in rep.mods if m.family == "life")
            self.assertEqual(life_mod.tier, 1)
            junk_p = next(m for m in rep.mods if m.side == "prefix" and m.family != "life")
            junk_s = next(m for m in rep.mods if m.side == "suffix")
            _, jp_fam = pool_obj.find_family(junk_p.family)
            _, js_fam = pool_obj.find_family(junk_s.family)
            self.assertEqual(junk_p.tier, max(t[0] for t in jp_fam["tiers"]))
            self.assertEqual(junk_s.tier, max(t[0] for t in js_fam["tiers"]))

    def test_abyssal_lord_omen_1_0_pricing_and_slot_rules_in_mdp(self):
        """Abyssal Lord Omens use live PoE2 1.0 names first (with legacy fallback), slot-appropriate bones in compare_next_actions & solve_mdp, and no Catalysts on non-Jewellery slots in solve_mdp."""
        it = Item("Gold Ring", 82, self.pool)
        it.rarity = "rare"

        # 1. Live 1.0 Abyssal Lord Omen names take priority for all 3 lords (no silent fallback to 1.5 ex!)
        live_prices = {
            "Exalted Orb": 1.0,
            "Preserved Collarbone": 50.0,
            "Omen of the Sovereign": 42.0,
            "Omen of the Liege": 33.0,
            "Omen of the Blackblooded": 19.0,
            "Omen of Dextral Necromancy": 3.0,
            "Omen of Abyssal Echoes": 30.0,
        }
        rows_live = compare_next_actions(
            it, ["hyb_ltng_chaos", "hyb_fire_chaos", "hyb_cold_chaos"], 0, live_prices, side="suffix"
        )
        ulaman_row = next(r for r in rows_live if r["action"] == "Collarbone + Ulaman Omen (suffix) + Dextral Necro")
        amanamu_row = next(r for r in rows_live if r["action"] == "Collarbone + Amanamu Omen (suffix) + Dextral Necro")
        kurgal_row = next(r for r in rows_live if r["action"] == "Collarbone + Kurgal Omen (suffix) + Dextral Necro")
        self.assertAlmostEqual(ulaman_row["cost_ex"], 50.0 + 3.0 + 42.0, places=6)
        self.assertAlmostEqual(amanamu_row["cost_ex"], 50.0 + 3.0 + 33.0, places=6)
        self.assertAlmostEqual(kurgal_row["cost_ex"], 50.0 + 3.0 + 19.0, places=6)

        # 2. Both 1.0 and legacy present -> 1.0 name wins
        both_prices = dict(live_prices)
        both_prices["Omen of Sovereign Necromancy"] = 999.0
        rows_both = compare_next_actions(it, ["hyb_ltng_chaos"], 0, both_prices, side="suffix")
        ulaman_both = next(r for r in rows_both if r["action"] == "Collarbone + Ulaman Omen (suffix) + Dextral Necro")
        self.assertAlmostEqual(ulaman_both["cost_ex"], 50.0 + 3.0 + 42.0, places=6)

        # 3. Legacy fallback works when 1.0 name is absent
        legacy_prices = {
            "Exalted Orb": 1.0,
            "Preserved Collarbone": 50.0,
            "Omen of Sovereign Necromancy": 27.0,
            "Omen of Dextral Necromancy": 3.0,
        }
        rows_legacy = compare_next_actions(it, ["hyb_ltng_chaos"], 0, legacy_prices, side="suffix")
        ulaman_leg = next(r for r in rows_legacy if r["action"] == "Collarbone + Ulaman Omen (suffix) + Dextral Necro")
        self.assertAlmostEqual(ulaman_leg["cost_ex"], 50.0 + 3.0 + 27.0, places=6)

        # 4. Weapon slot uses Preserved Jawbone (not hardcoded Collarbone) for faction omens
        wep_pool = Pool({
            "prefixes": [{"family": "phys_att", "text": "Adds #", "tags": ["physical"], "tiers": [[1, 70, 10, 20, 1000]]}],
            "suffixes": [{"family": "fire_res", "text": "+#% Fire", "tags": ["fire"], "tiers": [[1, 70, 30, 40, 1000]]}],
            "desecrated": {"ulaman": {"prefix": [], "suffix": [["hyb_fire_chaos", "+#% Fire/Chaos", 12, 16]]}},
            "bases": {"Omen Sceptre": {"max_quality": 20}},
        })
        wep = Item("Omen Sceptre", 82, wep_pool)
        wep.rarity = "rare"
        wep_prices = {
            "Exalted Orb": 1.0,
            "Preserved Jawbone": 17.0,
            "Preserved Collarbone": 500.0,
            "Omen of the Sovereign": 4.5,
            "Omen of Dextral Necromancy": 1.0,
        }
        wep_rows = compare_next_actions(wep, ["hyb_fire_chaos"], 0, wep_prices, side="suffix")
        jaw_row = next(r for r in wep_rows if "Ulaman Omen" in r["action"] and "Echoes" not in r["action"])
        self.assertTrue(jaw_row["action"].startswith("Jawbone + Ulaman Omen"))
        self.assertAlmostEqual(jaw_row["cost_ex"], 17.0 + 1.0 + 4.5, places=6)

        # 5. solve_mdp enforces _slot_craft_rules on non-Jewellery slots (NO Catalysts even if allow_catalysts=True, uses Rib not Collarbone)
        helm_pool = Pool({
            "prefixes": [
                {"family": "life", "text": "+# to maximum Life", "tags": ["life"], "tiers": [[1, 70, 100, 120, 200]]},
                {"family": "mana", "text": "+# to maximum Mana", "tags": ["mana"], "tiers": [[1, 1, 10, 20, 2000]]},
            ],
            "suffixes": [
                {"family": "fire_res", "text": "+#% to Fire Resistance", "tags": ["fire"], "tiers": [[1, 70, 40, 45, 200]]},
                {"family": "light_radius", "text": "#% Light", "tags": [], "tiers": [[1, 1, 5, 10, 2000]]},
            ],
            "desecrated": {"desecrated": {"prefix": [], "suffix": []}},
            "bases": {"Ancestral Tiara": {"max_quality": 20}},
        })
        helm_spec = {
            "name": "Helmet Slot Rules Check",
            "base": "Ancestral Tiara",
            "ilvl": 82,
            "base_cost": 100.0,
            "start_rarity": "rare",
            "start_hits": [0],
            "targets": [
                {"label": "T1 Life", "side": "prefix", "families": ["life"], "max_tier": 1},
                {"label": "T1 Fire Res", "side": "suffix", "families": ["fire_res"], "max_tier": 1},
            ],
            "allow_catalysts": True,
            "allow_desecrate": True,
            "allow_annul": False,
            "allow_omen_of_light": False,
        }
        helm_prices = {
            "Exalted Orb": 200.0,
            "Greater Exalted Orb": 250.0,
            "Perfect Exalted Orb": 400.0,
            "Omen of Sinistral Exaltation": 10.0,
            "Omen of Dextral Exaltation": 10.0,
            "Omen of Catalysing Exaltation": 0.1,
            "Xoph's Catalyst": 0.1,
            "Flesh Catalyst": 0.1,
            "Preserved Rib": 11.0,
            "Preserved Collarbone": 999.0,
            "Omen of Dextral Necromancy": 1.0,
            "Omen of Abyssal Echoes": 5.0,
        }
        res = solve_mdp(helm_spec, helm_pool, helm_prices, mc_rollouts=0)
        actions_taken = [row["action"] for row in res["policy"]]
        self.assertTrue(actions_taken)
        self.assertFalse(any("Catalyst" in a or "Catalysing" in a for a in actions_taken))
        self.assertFalse(any("Collarbone" in a for a in actions_taken))
        rib_row = next(row for row in res["policy"] if row["action"].startswith("Rib (suffix)"))
        self.assertAlmostEqual(rib_row["step_cost_ex"], 11.0 + 1.0, delta=6.0)

    def test_parse_item_text_multiblock_pob_tags_dual_rarity_and_1_0_mods(self):
        """parse_item_text parses all mod blocks, respects Prefix/Suffix headers for dual Rarity, strips PoB tags & Unscalable Value, and recognizes PoE2 1.0 mods."""
        from poe2_craftsim import Pool, parse_item_text, poe2db_slot_to_pool_dict

        slot = {
            "prefix": [
                {"family": "LocalIncreasedEnergyShield", "tiers": [{"ilvl": 74, "str": "+(61\u201473) to maximum Energy Shield", "weight": 1000}]},
                {"family": "LocalIncreasedPhysicalDamageReductionRating", "tiers": [{"ilvl": 74, "str": "+(130\u2014150) to Armour", "weight": 1000}]},
                {"family": "ItemFoundRarityIncreasePrefix", "tiers": [{"ilvl": 54, "str": "(21\u201425)% increased Rarity of Items found", "weight": 500}]},
            ],
            "suffix": [
                {"family": "ItemFoundRarityIncrease", "tiers": [{"ilvl": 40, "str": "(15\u201419)% increased Rarity of Items found", "weight": 500}]},
                {"family": "FireResistance", "tiers": [{"ilvl": 74, "str": "+(41\u201445)% to Fire Resistance", "weight": 1000}]},
            ],
        }
        pool = Pool(poe2db_slot_to_pool_dict(slot, "Helmet (INT)"))

        # 1. Multi-block Alt-copy with metadata, rune/implicit blocks, fractured/explicit block,
        #    separate desecrated block, separate crafted block, dual Rarity headers, and Unscalable Value
        alt_txt = (
            "Item Class: Helmets\n"
            "Rarity: Rare\n"
            "Brimstone Visage\n"
            "Ancestral Tiara\n"
            "--------\n"
            "Quality: +20% (augmented)\n"
            "Armour: 145 (augmented)\n"
            "Energy Shield: 310 (augmented)\n"
            "--------\n"
            "Requirements:\n"
            "Level: 72\n"
            "Int: 140\n"
            "--------\n"
            "Sockets: S S\n"
            "--------\n"
            "Item Level: 82\n"
            "--------\n"
            "{ Rune Modifier }\n"
            "+12% to Fire Resistance (rune)\n"
            "--------\n"
            "{ Implicit Modifier }\n"
            "15% increased Rarity of Items found\n"
            "--------\n"
            "{ Fractured Prefix Modifier \"Scintillating\" (Tier: 1) }\n"
            "+70(61-73) to maximum Energy Shield\n"
            "{ Prefix Modifier \"Dragon's\" (Tier: 1) }\n"
            "24(21-25)% increased Rarity of Items found\n"
            "{ Prefix Modifier \"Reinforced\" (Tier: 1) }\n"
            "+145(130-150) to Armour\n"
            "--------\n"
            "{ Desecrated Suffix Modifier \"of the Lich\" }\n"
            "Minions' Strikes have Melee Splash \u2014 Unscalable Value (desecrated)\n"
            "{ Suffix Modifier \"of Excavation\" (Tier: 1) }\n"
            "17(15-19)% increased Rarity of Items found\n"
            "--------\n"
            "{ Crafted Suffix Modifier \"of Reservation\" }\n"
            "Minion Skills have 12% increased Spirit Reservation Efficiency \u2014 Unscalable Value (crafted)\n"
            "--------\n"
            "Corrupted\n"
        )
        it = parse_item_text(alt_txt, pool, default_base="Ancestral Tiara", default_ilvl=82)
        self.assertTrue(it.corrupted)
        by_fam = {m.family: m for m in it.mods}
        self.assertNotIn("fire_res", by_fam)  # rune skipped
        self.assertIn("flat_es", by_fam)
        self.assertTrue(by_fam["flat_es"].fractured)
        self.assertIn("localincreasedphysicaldamagereductionrating", by_fam)
        self.assertEqual(by_fam["localincreasedphysicaldamagereductionrating"].value, 145)
        # Dual Rarity MUST NOT be inverted: 24% -> rarity_p (prefix), 17% -> rarity_s (suffix)
        self.assertIn("rarity_p", by_fam)
        self.assertEqual(by_fam["rarity_p"].side, "prefix")
        self.assertEqual(by_fam["rarity_p"].value, 24)
        self.assertIn("rarity_s", by_fam)
        self.assertEqual(by_fam["rarity_s"].side, "suffix")
        self.assertEqual(by_fam["rarity_s"].value, 17)
        # Subsequent -------- blocks MUST NOT be dropped
        self.assertIn("minion_melee_splash", by_fam)
        self.assertTrue(by_fam["minion_melee_splash"].desecrated)
        self.assertEqual(by_fam["minion_melee_splash"].value, 1)
        self.assertIn("spirit_reservation_efficiency", by_fam)
        self.assertTrue(by_fam["spirit_reservation_efficiency"].crafted)
        self.assertEqual(by_fam["spirit_reservation_efficiency"].value, 12)

        # 2. Single Prefix Rarity with { Prefix Modifier } header must map to rarity_p (not rarity_s!)
        single_p = parse_item_text(
            "Rarity: Rare\nTest\nAncestral Tiara\n--------\nItem Level: 82\n--------\n"
            "{ Prefix Modifier \"Dragon's\" (Tier: 1) }\n23(21-25)% increased Rarity of Items found\n",
            pool,
        )
        self.assertEqual([(m.family, m.side, m.value) for m in single_p.mods], [("rarity_p", "prefix", 23)])

        # 3. PoB inline tags ({desecrated}, {crafted}, {fractured}, {implicit}) + PoE2 1.0 Minion mods
        pob_txt = (
            "Rarity: RARE\n"
            "Necro Crown\n"
            "Ancestral Tiara\n"
            "Item Level: 82\n"
            "{implicit}+20% to Fire Resistance\n"
            "{fractured}Minions have 28% increased maximum Life\n"
            "{desecrated}Minions deal 42% increased Damage with Command Skills \u2014 Unscalable Value\n"
            "{crafted}Temporary Minion Skills have +1 to Limit of Minions summoned \u2014 Unscalable Value\n"
        )
        pob_it = parse_item_text(pob_txt, pool, default_base="Ancestral Tiara", default_ilvl=82)
        pob_by_fam = {m.family: m for m in pob_it.mods}
        self.assertNotIn("fire_res", pob_by_fam)
        self.assertNotIn("maximumlifeincreasepercent", pob_by_fam)
        self.assertIn("minion_life", pob_by_fam)
        self.assertTrue(pob_by_fam["minion_life"].fractured)
        self.assertEqual(pob_by_fam["minion_life"].value, 28)
        self.assertIn("minion_command_damage", pob_by_fam)
        self.assertTrue(pob_by_fam["minion_command_damage"].desecrated)
        self.assertEqual(pob_by_fam["minion_command_damage"].value, 42)
        self.assertIn("temp_minion_limit", pob_by_fam)
        self.assertTrue(pob_by_fam["temp_minion_limit"].crafted)
        self.assertEqual(pob_by_fam["temp_minion_limit"].value, 1)

    def test_desecrate_protects_unrevealed_forgemark_and_negative_bloodmarks(self):
        """op_desecrate(allow_full=True) never deletes an unrevealed Forgemark, and poe2db parses negative Bloodmark ranges."""
        from poe2_craftsim import Crafter, Item, Mod, Pool, poe2db_slot_to_pool_dict
        from poe2_craftsim.poe2db import _parse_bounds

        # 1. Negative Bloodmark range parsing (em-dash, ASCII hyphen, single negative, signed span)
        self.assertEqual(_parse_bounds("(-25\u2014-15)% to Fire Resistance"), (-25, -15))
        self.assertEqual(_parse_bounds("(-25--15)% to Cold Resistance"), (-25, -15))
        self.assertEqual(_parse_bounds("-12% to Lightning Resistance"), (-12, -12))
        self.assertEqual(_parse_bounds("(-10\u201410) to Strength"), (-10, 10))

        slot = {
            "prefix": [
                {"family": "LocalIncreasedEnergyShield", "tiers": [{"ilvl": 74, "str": "+(50\u201465) to maximum Energy Shield", "weight": 1000}]},
                {"family": "LocalIncreasedEnergyShieldPercent", "tiers": [{"ilvl": 74, "str": "(70\u201490)% increased Energy Shield", "weight": 1000}]},
                {"family": "MovementVelocity", "tiers": [{"ilvl": 82, "str": "35% increased Movement Speed", "weight": 1000}]},
                {"family": "IncreasedLife", "tiers": [{"ilvl": 74, "str": "+(60\u201480) to maximum Life", "weight": 1000}]},
            ],
            "suffix": [
                {"family": "FireResistance", "tiers": [{"ilvl": 74, "str": "+(41\u201445)% to Fire Resistance", "weight": 1000}]},
            ],
            "bloodmark": [
                {"gen": "suffix", "ilvl": 65, "weight": 1, "str": "(-25\u2014-15)% to Fire Resistance"},
            ],
        }
        pool = Pool(poe2db_slot_to_pool_dict(slot, "Boots (INT)"))
        self.assertEqual((pool.raw["bloodmarks"][0]["lo"], pool.raw["bloodmarks"][0]["hi"]), (-25, -15))

        prices = {"Incurable Hide": 55.0, "Preserved Rib": 12.0, "Bloodvial of Eldra": 44.0}

        # 2. op_bloodvial rolls inside [-25, -15]
        it_bm = Item("Bound Sandals", 82, pool)
        it_bm.rarity = "rare"
        it_bm.mods.append(Mod("fire_res", "suffix", 1, 74, 42, "Fire Res", ["fire"]))
        cr_bm = Crafter({"start": {"base": "Bound Sandals", "ilvl": 82}}, pool, None, prices, rng=random.Random(13))
        self.assertTrue(cr_bm.op_bloodvial(it_bm, {"name": "Bloodvial of Eldra", "target_family": "fire_res"}))
        bm_mod = next(m for m in it_bm.mods if "bloodmark" in m.tags)
        self.assertTrue(bm_mod.fractured)
        self.assertEqual((bm_mod.lo, bm_mod.hi), (-25, -15))
        self.assertGreaterEqual(bm_mod.value, -25)
        self.assertLessEqual(bm_mod.value, -15)

        # 3. op_desecrate(allow_full=True) NEVER removes an unrevealed Forgemark across many seeds
        for seed in range(30):
            it = Item("Bound Sandals", 82, pool)
            it.rarity = "rare"
            it.mods.append(Mod("flat_es", "prefix", 1, 74, 60, "+# ES", ["defence"]))
            it.mods.append(Mod("inc_es", "prefix", 1, 74, 85, "#% inc ES", ["defence"]))
            it.mods.append(Mod("move_speed", "prefix", 1, 82, 35, "#% MS", ["speed"]))
            cr = Crafter({"start": {"base": "Bound Sandals", "ilvl": 82}}, pool, None, prices, rng=random.Random(seed))
            self.assertTrue(cr.op_forgemark(it, {"name": "Incurable Hide", "target_family": "move_speed", "unrevealed_only": True}))
            self.assertEqual(len(it.side("prefix")), 3)
            self.assertTrue(cr.op_desecrate(it, {"bone": "Preserved Rib", "side": "prefix", "allow_full": True}))
            self.assertTrue(any(m.family == "__forgemark__" and m.unrevealed for m in it.mods))

        # 4. When the ONLY non-fractured prefix is an unrevealed Forgemark, op_desecrate(allow_full=True) refuses
        it_locked = Item("Bound Sandals", 82, pool)
        it_locked.rarity = "rare"
        it_locked.mods.append(Mod("flat_es", "prefix", 1, 74, 60, "+# ES", ["defence"], fractured=True))
        it_locked.mods.append(Mod("inc_es", "prefix", 1, 74, 85, "#% inc ES", ["defence"], fractured=True))
        it_locked.mods.append(Mod("__forgemark__", "prefix", 0, 35, 0, "Unrevealed Forgemark", unrevealed=True))
        cr_locked = Crafter({"start": {"base": "Bound Sandals", "ilvl": 82}}, pool, None, prices, rng=random.Random(1))
        self.assertFalse(cr_locked.op_desecrate(it_locked, {"bone": "Preserved Rib", "side": "prefix", "allow_full": True}))
        self.assertTrue(any(m.family == "__forgemark__" and m.unrevealed for m in it_locked.mods))

    def test_version_matches_pyproject(self):
        """Package __version__ matches pyproject.toml version (0.3.0)."""
        import poe2_craftsim

        with open(os.path.join(ROOT, "pyproject.toml"), encoding="utf-8") as f:
            txt = f.read()
        self.assertIn(f'version = "{poe2_craftsim.__version__}"', txt)
        self.assertEqual(poe2_craftsim.__version__, "0.3.0")

    def test_poe2_1_0_currency_min_ilvl_and_sinistral_necromancy_full_side(self):
        """PoE 2 1.0 currency ilvl floors (44/70 Transmute+Augment, 35/50 Regal/Exalt/Chaos, Ancient 40, Gnawed<=64) and 3P/0S + Sinistral Necromancy."""
        from poe2_craftsim import CURRENCY_MIN_ILVL, GNAWED_BONE_MAX_ILVL

        # 1. Verified 1.0 floors
        self.assertEqual(CURRENCY_MIN_ILVL["greater_magic"], 44)
        self.assertEqual(CURRENCY_MIN_ILVL["perfect_magic"], 70)
        self.assertEqual(CURRENCY_MIN_ILVL["greater_transmute"], 44)
        self.assertEqual(CURRENCY_MIN_ILVL["perfect_transmute"], 70)
        self.assertEqual(CURRENCY_MIN_ILVL["greater_augment"], 44)
        self.assertEqual(CURRENCY_MIN_ILVL["perfect_augment"], 70)
        self.assertEqual(CURRENCY_MIN_ILVL["greater"], 35)
        self.assertEqual(CURRENCY_MIN_ILVL["perfect"], 50)
        self.assertEqual(CURRENCY_MIN_ILVL["ancient_bone"], 40)
        self.assertEqual(GNAWED_BONE_MAX_ILVL, 64)

        prices = dict(self.prices)
        prices.update({
            "Greater Orb of Transmutation": 1.0,
            "Perfect Orb of Transmutation": 10.0,
            "Greater Orb of Augmentation": 1.2,
            "Perfect Orb of Augmentation": 80.0,
            "Greater Regal Orb": 5.0,
            "Perfect Regal Orb": 20.0,
            "Greater Exalted Orb": 4.0,
            "Perfect Exalted Orb": 40.0,
            "Greater Chaos Orb": 20.0,
            "Perfect Chaos Orb": 100.0,
            "Gnawed Collarbone": 2.0,
            "Preserved Collarbone": 30.0,
            "Ancient Collarbone": 400.0,
            "Omen of Sinistral Necromancy": 2.0,
            "Omen of Dextral Necromancy": 2.0,
        })
        cr = Crafter({"start": {"base": "Gold Ring", "ilvl": 82}}, self.pool, self.valuer, prices, rng=random.Random(17))

        # 2. Hard item.ilvl >= min_ilvl gates for Greater/Perfect Transmute, Augment, Regal, Exalt, Chaos, Ancient & Gnawed
        it_43 = Item("Gold Ring", 43, self.pool)
        self.assertFalse(cr.op_transmute(it_43, {"grade": "greater"}))
        self.assertEqual(it_43.rarity, "normal")
        self.assertEqual(it_43.cost, 0.0)

        it_69 = Item("Gold Ring", 69, self.pool)
        self.assertFalse(cr.op_transmute(it_69, {"grade": "perfect"}))
        self.assertTrue(cr.op_transmute(it_69, {"grade": "greater"}))
        self.assertFalse(cr.op_augment(it_69, {"grade": "perfect"}))
        self.assertTrue(cr.op_augment(it_69, {"grade": "greater"}))

        it_70 = Item("Gold Ring", 70, self.pool)
        self.assertTrue(cr.op_transmute(it_70, {"grade": "perfect"}))
        self.assertTrue(cr.op_augment(it_70, {"grade": "perfect"}))
        # exact_add_distribution enforces hard ilvl gate too
        it_e69 = Item("Gold Ring", 69, self.pool)
        it_e69.rarity = "magic"
        self.assertEqual(exact_add_distribution(it_e69, side="prefix", grade="perfect_magic"), [])
        it_e70 = Item("Gold Ring", 70, self.pool)
        it_e70.rarity = "magic"
        dist_70 = exact_add_distribution(it_e70, side="suffix", grade="perfect_magic")
        # Family Retention at min_ilvl=70 keeps families whose T1 < 70 (e.g. all_attr T1)
        self.assertIn("all_attr", {d["family"] for d in dist_70})

        it_34 = Item("Gold Ring", 34, self.pool)
        it_34.rarity = "magic"
        it_34.mods.append(Mod("life", "prefix", 5, 20, 40, "+# Life"))
        self.assertFalse(cr.op_regal(it_34, {"grade": "greater"}))
        it_34.rarity = "rare"
        self.assertFalse(cr.op_exalt(it_34, {"grade": "greater"}))
        self.assertFalse(cr.op_chaos(it_34, {"grade": "greater"}))

        it_49 = Item("Gold Ring", 49, self.pool)
        it_49.rarity = "rare"
        it_49.mods.append(Mod("life", "prefix", 4, 30, 60, "+# Life"))
        self.assertFalse(cr.op_exalt(it_49, {"grade": "perfect"}))
        self.assertFalse(cr.op_chaos(it_49, {"grade": "perfect"}))

        # Ancient bone requires item ilvl >= 40; Gnawed requires item ilvl <= 64
        it_39 = Item("Gold Ring", 39, self.pool)
        it_39.rarity = "rare"
        it_39.mods.append(Mod("life", "prefix", 5, 20, 40, "+# Life"))
        self.assertFalse(cr.op_desecrate(it_39, {"bone": "Ancient Collarbone", "side": "suffix"}))
        self.assertTrue(cr.op_desecrate(it_39, {"bone": "Gnawed Collarbone", "side": "suffix"}))

        it_65 = Item("Gold Ring", 65, self.pool)
        it_65.rarity = "rare"
        it_65.mods.append(Mod("life", "prefix", 3, 45, 80, "+# Life"))
        self.assertFalse(cr.op_desecrate(it_65, {"bone": "Gnawed Collarbone", "side": "suffix"}))
        self.assertTrue(cr.op_desecrate(it_65, {"bone": "Ancient Collarbone", "side": "suffix"}))

        # 3. 3P/0S + Omen of Sinistral Necromancy (full target side while opposite side < 3):
        #    works cleanly WITHOUT allow_full, removes 1 random unfractured prefix, adds veiled desecrated prefix,
        #    leaves 0 suffixes untouched, and preserves fractured prefixes!
        for seed in range(25):
            it_3p0s = Item("Gold Ring", 82, self.pool)
            it_3p0s.rarity = "rare"
            it_3p0s.mods.append(Mod("phys_att", "prefix", 1, 75, 20, "Phys", fractured=True))
            it_3p0s.mods.append(Mod("life", "prefix", 1, 75, 110, "Life"))
            it_3p0s.mods.append(Mod("mana", "prefix", 1, 75, 90, "Mana"))
            cr_s = Crafter({"start": {"base": "Gold Ring", "ilvl": 82}}, self.pool, self.valuer, prices, rng=random.Random(seed))
            self.assertTrue(cr_s.op_desecrate(
                it_3p0s,
                {"bone": "Preserved Collarbone", "omen": "Omen of Sinistral Necromancy", "unrevealed_only": True},
            ))
            self.assertEqual(len(it_3p0s.side("prefix")), 3)
            self.assertEqual(len(it_3p0s.side("suffix")), 0)
            self.assertTrue(any(m.family == "phys_att" and m.fractured for m in it_3p0s.mods))
            des_mods = [m for m in it_3p0s.mods if m.desecrated and m.unrevealed]
            self.assertEqual(len(des_mods), 1)
            self.assertEqual(des_mods[0].side, "prefix")
            self.assertAlmostEqual(it_3p0s.cost, 32.0, places=4)

        # Also verify 3P/2S + Sinistral Necromancy (revealed) removes a prefix and leaves both suffixes intact
        it_3p2s = Item("Gold Ring", 82, self.pool)
        it_3p2s.rarity = "rare"
        for fam in ("phys_att", "life", "mana"):
            it_3p2s.mods.append(Mod(fam, "prefix", 1, 75, 50, fam))
        for fam in ("fire_res", "cold_res"):
            it_3p2s.mods.append(Mod(fam, "suffix", 1, 75, 42, fam))
        self.assertTrue(cr.op_desecrate(it_3p2s, {"bone": "Preserved Collarbone", "omen": "Omen of Sinistral Necromancy"}))
        self.assertEqual(len(it_3p2s.side("prefix")), 3)
        self.assertEqual(len(it_3p2s.side("suffix")), 2)
        self.assertEqual({m.family for m in it_3p2s.side("suffix")}, {"fire_res", "cold_res"})
        self.assertEqual(len([m for m in it_3p2s.side("prefix") if m.desecrated]), 1)

    def test_patch_1_0_1_bloodvial_slot_eligibility_and_komaki_sceptre(self):
        """1.0.1: Bloodvial of Eldra adds Shield/Focus/Buckler; Komaki works on Sceptres/weapons (not Quivers); Rithva/Sevira enforce slot & ilvl gates."""
        from poe2_craftsim import BLOODVIAL_RULES, Crafter, Item, Mod, Pool, is_bloodvial_eligible

        self.assertEqual(
            BLOODVIAL_RULES["Bloodvial of Eldra"]["slots"],
            frozenset({"helmet", "boots", "gloves", "body_armour", "shield", "focus", "buckler"}),
        )

        # Static slot eligibility matrix
        for base in ("Ancestral Tiara", "Bound Sandals", "Velvet Gloves", "Vaal Regalia", "Tasalian Focus", "Crest Shield", "Tower Shield", "Targe", "Ornate Buckler"):
            self.assertTrue(is_bloodvial_eligible("Bloodvial of Eldra", base), base)
        for base in ("Gold Ring", "Solar Amulet", "Enriched Crimson Amulet", "Belt", "Omen Sceptre", "Quiver"):
            self.assertFalse(is_bloodvial_eligible("Bloodvial of Eldra", base), base)

        for base in ("Omen Sceptre", "One-Hand Sword", "Dagger", "Spike Trap", "Attuned Wand"):
            self.assertTrue(is_bloodvial_eligible("Bloodvial of Komaki", base), base)
        for base in ("Quiver", "Tasalian Focus", "Gold Ring", "Belt"):
            self.assertFalse(is_bloodvial_eligible("Bloodvial of Komaki", base), base)

        self.assertTrue(is_bloodvial_eligible("Bloodvial of Rithva", "Gold Ring"))
        self.assertTrue(is_bloodvial_eligible("Bloodvial of Rithva", "Enriched Crimson Amulet"))
        self.assertFalse(is_bloodvial_eligible("Bloodvial of Rithva", "Belt"))
        self.assertTrue(is_bloodvial_eligible("Bloodvial of Sevira", "Enriched Bloodstone Amulet"))
        self.assertTrue(is_bloodvial_eligible("Bloodvial of Sevira", "Belt"))
        self.assertFalse(is_bloodvial_eligible("Bloodvial of Sevira", "Gold Ring"))

        # Runtime enforcement in op_bloodvial for Eldra (Focus/Shield/Buckler legal, Belt/Ring blocked) & Komaki (Sceptre legal, Quiver blocked)
        bm_pool = Pool({
            "prefixes": [],
            "suffixes": [{"family": "fire_res", "text": "+#% Fire", "tags": ["fire"], "tiers": [[1, 70, 30, 40, 1000]]}],
            "bloodmarks": [{"side": "suffix", "ilvl": 65, "weight": 1, "text": "Bloodmark Mod", "lo": 10, "hi": 15, "family": "bm_test"}],
        })
        prices = {
            "Bloodvial of Eldra": 40.0,
            "Bloodvial of Komaki": 35.0,
            "Bloodvial of Sevira": 50.0,
        }
        cr = Crafter({"start": {"base": "Tasalian Focus", "ilvl": 82}}, bm_pool, None, prices, rng=random.Random(3))

        for base in ("Tasalian Focus", "Tower Shield", "Ornate Buckler"):
            it = Item(base, 82, bm_pool)
            it.rarity = "rare"
            it.mods.append(Mod("fire_res", "suffix", 1, 70, 35, "Fire Res"))
            self.assertTrue(cr.op_bloodvial(it, {"name": "Bloodvial of Eldra"}), base)
            self.assertTrue(any(m.fractured and "bloodmark" in m.tags for m in it.mods), base)

        it_belt = Item("Heavy Belt", 82, bm_pool)
        it_belt.rarity = "rare"
        it_belt.mods.append(Mod("fire_res", "suffix", 1, 70, 35, "Fire Res"))
        self.assertFalse(cr.op_bloodvial(it_belt, {"name": "Bloodvial of Eldra"}))
        self.assertEqual(it_belt.cost, 0.0)
        self.assertTrue(cr.op_bloodvial(it_belt, {"name": "Bloodvial of Sevira"}))

        it_sceptre = Item("Omen Sceptre", 82, bm_pool)
        it_sceptre.rarity = "rare"
        it_sceptre.mods.append(Mod("fire_res", "suffix", 1, 70, 35, "Fire Res"))
        self.assertTrue(cr.op_bloodvial(it_sceptre, {"name": "Bloodvial of Komaki"}))

        it_quiver = Item("Broadhead Quiver", 82, bm_pool)
        it_quiver.rarity = "rare"
        it_quiver.mods.append(Mod("fire_res", "suffix", 1, 70, 35, "Fire Res"))
        self.assertFalse(cr.op_bloodvial(it_quiver, {"name": "Bloodvial of Komaki"}))

    def test_patch_1_0_1_abyssal_lord_omens_swords_traps_daggers(self):
        """1.0.1: Omen of the Blackblooded, Sovereign, and Liege work on Swords, Traps, and Daggers (Jawbone, no Catalysts)."""
        from poe2_craftsim.exact import _slot_craft_rules

        wep_pool = Pool({
            "prefixes": [{"family": "phys_att", "text": "Adds #", "tags": ["physical"], "tiers": [[1, 70, 10, 20, 1000]]}],
            "suffixes": [{"family": "fire_res", "text": "+#% Fire", "tags": ["fire"], "tiers": [[1, 70, 30, 40, 1000]]}],
            "desecrated": {
                "ulaman": {"prefix": [], "suffix": [["hyb_ltng_chaos", "+#% Ltng/Chaos", 12, 16]]},
                "amanamu": {"prefix": [], "suffix": [["hyb_fire_chaos", "+#% Fire/Chaos", 12, 16]]},
                "kurgal": {"prefix": [], "suffix": [["hyb_cold_chaos", "+#% Cold/Chaos", 12, 16]]},
            },
        })
        prices = {
            "Exalted Orb": 1.0,
            "Preserved Jawbone": 15.0,
            "Omen of the Sovereign": 12.0,
            "Omen of the Liege": 14.0,
            "Omen of the Blackblooded": 11.0,
            "Omen of Dextral Necromancy": 2.0,
        }
        for base in ("One-Hand Sword", "Spike Trap", "Trap", "Dagger"):
            allow_cat, pbone, abone, allow_lords = _slot_craft_rules(base)
            self.assertFalse(allow_cat, base)
            self.assertEqual(pbone, "Preserved Jawbone", base)
            self.assertEqual(abone, "Ancient Jawbone", base)
            self.assertTrue(allow_lords, base)

            it = Item(base, 82, wep_pool)
            it.rarity = "rare"
            rows = compare_next_actions(
                it, ["hyb_ltng_chaos", "hyb_fire_chaos", "hyb_cold_chaos"], 0, prices, side="suffix"
            )
            self.assertFalse(any("Catalyst" in r["action"] for r in rows), base)
            self.assertTrue(any("Jawbone + Ulaman Omen" in r["action"] for r in rows), base)
            self.assertTrue(any("Jawbone + Amanamu Omen" in r["action"] for r in rows), base)
            self.assertTrue(any("Jawbone + Kurgal Omen" in r["action"] for r in rows), base)

    def test_patch_1_0_1_sanguar_essences_all_crafted_and_echoes_upfront(self):
        """1.0.1: Sanguar/Bloodbound Essences enforce exact client weapon classes & ilvl 63; ALL Essences stamp {Crafted} & enforce 1/1 cap; Abyssal Echoes always paid upfront."""
        from poe2_craftsim import SANGUAR_ESSENCES, is_sanguar_essence_eligible, poe2db_slot_to_pool_dict

        self.assertIn("Essence of the Sanguar", SANGUAR_ESSENCES)
        self.assertIn("Bloodbound Essence", SANGUAR_ESSENCES)
        self.assertEqual(SANGUAR_ESSENCES["Essence of the Sanguar"]["ilvl"], 63)
        self.assertEqual((SANGUAR_ESSENCES["Essence of the Sanguar"]["lo"], SANGUAR_ESSENCES["Essence of the Sanguar"]["hi"]), (20, 30))
        self.assertEqual(SANGUAR_ESSENCES["Bloodbound Essence"]["ilvl"], 63)
        self.assertEqual((SANGUAR_ESSENCES["Bloodbound Essence"]["lo"], SANGUAR_ESSENCES["Bloodbound Essence"]["hi"]), (21, 27))
        for nm in ("Essence of the Sanguar", "Bloodbound Essence"):
            self.assertTrue(SANGUAR_ESSENCES[nm]["replaces"])
            self.assertTrue(SANGUAR_ESSENCES[nm]["crafted"])
            self.assertNotIn("slot_mods_pending_poe2db", SANGUAR_ESSENCES[nm])

        # Exact 1.0.1 weapon-class eligibility matrix
        for base in ("Attuned Wand", "Volatile Wand", "Pyrophyte Staff", "Staves"):
            self.assertTrue(is_sanguar_essence_eligible("Essence of the Sanguar", base), base)
        for base in ("Tasalian Focus", "Omen Sceptre", "Quarterstaff", "One-Hand Sword", "Gold Ring"):
            self.assertFalse(is_sanguar_essence_eligible("Essence of the Sanguar", base), base)
        for base in ("One-Hand Sword", "Two-Hand Axe", "Dagger", "Spike Trap", "Quarterstaff", "Crossbow", "Bow", "Spear", "Flail", "Talisman"):
            self.assertTrue(is_sanguar_essence_eligible("Bloodbound Essence", base), base)
        for base in ("Claw", "Attuned Wand", "Pyrophyte Staff", "Omen Sceptre", "Gold Ring", "Tasalian Focus"):
            self.assertFalse(is_sanguar_essence_eligible("Bloodbound Essence", base), base)

        # 1. poe2db_slot_to_pool_dict flags Sanguar Essences as replaces=True & crafted=True, and Greater Essence as crafted=True
        sample = {
            "prefix": [{"family": "IncreasedLife", "tiers": [{"ilvl": 74, "weight": 1000, "str": "+(100—119) to maximum Life"}]}],
            "suffix": [{"family": "FireResistance", "tiers": [{"ilvl": 74, "weight": 1000, "str": "+(41—45)% to Fire Resistance"}]}],
            "essence": [
                {"gen": "prefix", "name": "Greater Essence of the Body", "str": "+(80—99) to maximum Life", "ilvl": 65},
                {"gen": "suffix", "name": "Essence of the Sanguar", "str": "Empowered Spells inflict Corrupted Blood on Hit equal to (20—30)% of Damage Dealt", "ilvl": 63},
                {"gen": "suffix", "name": "Bloodbound Essence", "str": "Critical Hits with this weapon inflict Corrupted Blood on Hit equal to (21—27)% of Damage Dealt", "ilvl": 63},
            ],
        }
        p = Pool(poe2db_slot_to_pool_dict(sample, "One-Hand Sword"))
        self.assertTrue(p.essences["Greater Essence of the Body"]["crafted"])
        self.assertFalse(p.essences["Greater Essence of the Body"]["replaces"])
        self.assertTrue(p.essences["Essence of the Sanguar"]["replaces"])
        self.assertTrue(p.essences["Essence of the Sanguar"]["crafted"])
        self.assertTrue(p.essences["Bloodbound Essence"]["replaces"])
        self.assertTrue(p.essences["Bloodbound Essence"]["crafted"])

        # 2. Greater Essence stamps crafted=True and BLOCKS a subsequent Perfect/Sanguar Essence (1/1 Crafted cap)
        prices = {
            "Greater Essence of the Body": 4.0,
            "Essence of the Sanguar": 80.0,
            "Bloodbound Essence": 90.0,
            "Omen of Dextral Crystallisation": 20.0,
        }
        cr = Crafter({"start": {"base": "Attuned Wand", "ilvl": 82}}, p, None, prices, rng=random.Random(5))
        it = Item("Attuned Wand", 82, p)
        it.rarity = "magic"
        it.mods.append(Mod("fire_res", "suffix", 1, 74, 42, "Fire Res"))
        self.assertTrue(cr.op_essence(it, {"name": "Greater Essence of the Body"}))
        self.assertTrue(it.has_crafted())
        self.assertEqual(it.rarity, "rare")
        # Attempting a second Essence (Sanguar) MUST fail without charging cost
        cost_before = it.cost
        self.assertFalse(cr.op_essence(it, {"name": "Essence of the Sanguar"}))
        self.assertEqual(it.cost, cost_before)

        # Illegal slot rejected with 0 cost: Bloodbound Essence on Gold Ring & Attuned Wand; Sanguar on Sword
        for bad_base, bad_ess in (("Gold Ring", "Bloodbound Essence"), ("Attuned Wand", "Bloodbound Essence"), ("One-Hand Sword", "Essence of the Sanguar")):
            it_bad = Item(bad_base, 82, p)
            it_bad.rarity = "rare"
            it_bad.mods.append(Mod("life", "prefix", 1, 74, 110, "Life"))
            self.assertFalse(cr.op_essence(it_bad, {"name": bad_ess}), (bad_base, bad_ess))
            self.assertEqual(it_bad.cost, 0.0)

        # On a clean Rare One-Hand Sword, Bloodbound Essence swaps a mod and stamps crafted=True
        it_clean = Item("One-Hand Sword", 82, p)
        it_clean.rarity = "rare"
        it_clean.mods.append(Mod("life", "prefix", 1, 74, 110, "Life"))
        self.assertTrue(cr.op_essence(it_clean, {"name": "Bloodbound Essence"}))
        self.assertTrue(it_clean.has_crafted())
        self.assertTrue(any(m.crafted and 21 <= m.value <= 27 for m in it_clean.mods))

        # On a clean Rare Attuned Wand, Essence of the Sanguar succeeds
        it_wand = Item("Attuned Wand", 82, p)
        it_wand.rarity = "rare"
        it_wand.mods.append(Mod("life", "prefix", 1, 74, 110, "Life"))
        self.assertTrue(cr.op_essence(it_wand, {"name": "Essence of the Sanguar"}))
        self.assertTrue(it_wand.has_crafted())
        self.assertTrue(any(m.crafted and 20 <= m.value <= 30 for m in it_wand.mods))

        # 3. Omen of Abyssal Echoes is ALWAYS consumed upfront on reveal — even on a 100% first-offer hit!
        echo_pool = Pool({
            "prefixes": [],
            "suffixes": [{"family": "fire_res", "text": "+#% Fire", "tags": ["fire"], "tiers": [[1, 70, 40, 45, 1000]]}],
            "desecrated": {"ulaman": {"prefix": [], "suffix": [["hyb_ltng_chaos", "+#% Ltng/Chaos", 13, 17]]}},
        })
        echo_prices = {
            "Exalted Orb": 1.0,
            "Preserved Collarbone": 50.0,
            "Omen of the Sovereign": 10.0,
            "Omen of Abyssal Echoes": 100.0,
        }
        it_echo = Item("Gold Ring", 82, echo_pool)
        it_echo.rarity = "rare"
        cr_echo = Crafter({"start": {"base": "Gold Ring", "ilvl": 82}}, echo_pool, None, echo_prices, rng=random.Random(1))
        # Guaranteed 100% hit on offer 1 (only 1 mod in Ulaman suffix pool) -> STILL pays full 100 ex Echoes!
        self.assertTrue(cr_echo.op_desecrate(it_echo, {
            "bone": "Preserved Collarbone",
            "side": "suffix",
            "pool": "ulaman",
            "pool_omen": "Omen of the Sovereign",
            "prefer": ["hyb_ltng_chaos"],
            "echoes": 1,
        }))
        self.assertAlmostEqual(it_echo.cost, 50.0 + 10.0 + 100.0, places=6)

        # compare_next_actions also charges full Echoes upfront (not (1 - p0) * price)
        it_cmp = Item("Gold Ring", 82, self.pool)
        it_cmp.rarity = "rare"
        cmp_prices = {
            "Exalted Orb": 1.0,
            "Preserved Collarbone": 50.0,
            "Omen of the Sovereign": 10.0,
            "Omen of Dextral Necromancy": 2.0,
            "Omen of Abyssal Echoes": 100.0,
        }
        rows = compare_next_actions(it_cmp, ["hyb_ltng_chaos"], 0, cmp_prices, side="suffix")
        no_echo = next(r for r in rows if r["action"] == "Collarbone + Ulaman Omen (suffix) + Dextral Necro")
        with_echo = next(r for r in rows if r["action"] == "Collarbone + Ulaman Omen (suffix) + Dextral Necro + Echoes")
        self.assertAlmostEqual(with_echo["cost_ex"] - no_echo["cost_ex"], 100.0, places=6)

    def test_patch_1_0_1_jewellery_mod_ranges_and_weights(self):
        """1.0.1: Bundled ring_pool.json and idempotent apply_patch_1_0_1_adjustments match exact 1.0.1 jewellery ranges & weights."""
        from poe2_craftsim import apply_patch_1_0_1_adjustments, poe2db_slot_to_pool_dict

        # 1. Bundled data/ring_pool.json updated to 1.0.1
        self.assertTrue(self.pool.raw.get("_patch_1_0_1_applied"))
        for fam_name in ("fire_pct", "cold_pct", "ltng_pct", "chaos_pct"):
            _, fam = self.pool.find_family(fam_name)
            self.assertEqual([(t[2], t[3], t[4]) for t in fam["tiers"]], [
                (12, 14, 750),
                (15, 18, 750),
                (19, 23, 750),
                (24, 28, 750),
                (29, 34, 750),
                (35, 40, 750),
            ], fam_name)
        _, cs = self.pool.find_family("cast_speed")
        self.assertTrue(all(t[4] == 1250 for t in cs["tiers"]))
        _, lr = self.pool.find_family("life_regen")
        self.assertTrue(all(t[4] == 800 for t in lr["tiers"]))
        self.assertTrue(self.pool.essences["Greater Essence of the Infinite"]["crafted"])

        # 2. Dynamic 1.0 Ring pool adjusted cleanly and idempotently by apply_patch_1_0_1_adjustments
        ring_1_0 = {
            "prefix": [{
                "family": "FireDamagePercentage",
                "tiers": [
                    {"ilvl": 8, "weight": 500, "str": "(8\u201412)% increased Fire Damage"},
                    {"ilvl": 16, "weight": 500, "str": "(13\u201417)% increased Fire Damage"},
                    {"ilvl": 33, "weight": 500, "str": "(18\u201422)% increased Fire Damage"},
                    {"ilvl": 46, "weight": 500, "str": "(23\u201428)% increased Fire Damage"},
                    {"ilvl": 65, "weight": 500, "str": "(29\u201434)% increased Fire Damage"},
                    {"ilvl": 75, "weight": 500, "str": "(35\u201440)% increased Fire Damage"},
                ],
            }],
            "suffix": [
                {"family": "IncreasedCastSpeed", "tiers": [{"ilvl": 60, "weight": 1000, "str": "(19\u201420)% increased Cast Speed"}]},
                {"family": "LifeRegeneration", "tiers": [{"ilvl": 47, "weight": 1000, "str": "(13\u201418) Life Regeneration per second"}]},
            ],
        }
        ring_adj = poe2db_slot_to_pool_dict(ring_1_0, "Ring", apply_1_0_1=True)
        ring_adj_2 = apply_patch_1_0_1_adjustments(ring_adj, "Ring")
        self.assertEqual(ring_adj, ring_adj_2)  # strictly idempotent!
        rp = Pool(ring_adj)
        _, fp = rp.find_family("fire_pct")
        self.assertEqual([(t[2], t[3], t[4]) for t in fp["tiers"]], [
            (12, 14, 750), (15, 18, 750), (19, 23, 750), (24, 28, 750), (29, 34, 750), (35, 40, 750),
        ])
        self.assertEqual(rp.find_family("cast_speed")[1]["tiers"][0][4], 1250)
        self.assertEqual(rp.find_family("life_regen")[1]["tiers"][0][4], 800)

        # 3. Dynamic 1.0 Amulet pool: Spell Damage 14-18..42-48, Cast Speed +25% (800->1000), Life Regen -20% (1000->800)
        amulet_1_0 = {
            "prefix": [{
                "family": "SpellDamage",
                "tiers": [
                    {"ilvl": 1, "weight": 1000, "str": "(9\u201414)% increased Spell Damage"},
                    {"ilvl": 16, "weight": 1000, "str": "(15\u201420)% increased Spell Damage"},
                    {"ilvl": 33, "weight": 1000, "str": "(21\u201426)% increased Spell Damage"},
                    {"ilvl": 46, "weight": 1000, "str": "(27\u201432)% increased Spell Damage"},
                    {"ilvl": 60, "weight": 1000, "str": "(33\u201438)% increased Spell Damage"},
                    {"ilvl": 75, "weight": 1000, "str": "(39\u201445)% increased Spell Damage"},
                ],
            }],
            "suffix": [
                {"family": "IncreasedCastSpeed", "tiers": [{"ilvl": 66, "weight": 800, "str": "(21\u201424)% increased Cast Speed"}]},
                {"family": "LifeRegeneration", "tiers": [{"ilvl": 75, "weight": 1000, "str": "(29\u201433) Life Regeneration per second"}]},
            ],
        }
        am_adj = poe2db_slot_to_pool_dict(amulet_1_0, "Amulet", apply_1_0_1=True)
        ap = Pool(am_adj)
        _, sd = ap.find_family("spelldamage")
        self.assertEqual([(t[2], t[3]) for t in sd["tiers"]], [
            (14, 18), (19, 23), (24, 28), (29, 34), (35, 41), (42, 48),
        ])
        self.assertEqual(ap.find_family("cast_speed")[1]["tiers"][0][4], 1000)
        self.assertEqual(ap.find_family("life_regen")[1]["tiers"][0][4], 800)

    def test_patch_1_0_1_new_items_slot_classifier_and_prices_categories(self):
        """1.0.1: Enriched Amulets, Bat Idol metadata, classify_item_slot edge cases (Ringmail != ring), and Idols/Verisium in CRAFT_TYPES."""
        from poe2_craftsim import PATCH_1_0_1_ITEMS, classify_item_slot
        from poe2_craftsim.prices import CRAFT_TYPES

        self.assertEqual(PATCH_1_0_1_ITEMS["Enriched Crimson Amulet"]["slot"], "amulet")
        self.assertEqual(PATCH_1_0_1_ITEMS["Enriched Bloodstone Amulet"]["slot"], "amulet")
        self.assertEqual(PATCH_1_0_1_ITEMS["Bat Idol"]["slot"], "idol")
        self.assertEqual(classify_item_slot("Enriched Crimson Amulet"), "amulet")
        self.assertEqual(classify_item_slot("Enriched Bloodstone Amulet"), "amulet")
        self.assertEqual(classify_item_slot("Bat Idol"), "idol")
        self.assertEqual(classify_item_slot("Ringmail"), "body_armour")
        self.assertEqual(classify_item_slot("Exquisite Vest"), "body_armour")
        self.assertEqual(classify_item_slot("Gold Ring"), "ring")
        self.assertIn("Idols", CRAFT_TYPES)
        self.assertIn("Verisium", CRAFT_TYPES)

    def test_patch_1_0_1_ring_pool_gamepack_parity(self):
        """Reconciled data/ring_pool.json matches PoE2 1.0.1 Mods.datc64 + Essences.datc64 + BaseItemTypes.datc64."""
        # 1. Reconciled Life T4-T1, Accuracy T8-T6, Mana Regen T2 ilvl, 2-tier Leech, Kill-gain, Desecrated, Bases
        _, life = self.pool.find_family("life")
        self.assertEqual([t[2:4] for t in life["tiers"][-4:]], [[60, 79], [80, 99], [100, 119], [120, 139]])
        _, acc = self.pool.find_family("accuracy")
        self.assertEqual([t[2:4] for t in acc["tiers"][:3]], [[11, 32], [33, 60], [61, 84]])
        _, mreg = self.pool.find_family("mana_regen")
        self.assertEqual(mreg["tiers"][-2][1], 55)
        _, ll = self.pool.find_family("life_leech")
        self.assertEqual(ll["tiers"], [[2, 21, 6, 7, 1000], [1, 38, 7, 8, 1000]])
        _, ml = self.pool.find_family("mana_leech")
        self.assertEqual(ml["tiers"], [[2, 21, 5, 6, 1000], [1, 38, 6, 7, 1000]])
        _, lk = self.pool.find_family("life_kill")
        self.assertEqual(lk["tiers"][-1], [1, 55, 41, 53, 750])
        _, mk = self.pool.find_family("mana_kill")
        self.assertEqual(mk["tiers"][-1], [1, 56, 21, 27, 750])

        # 2. Ring Essences: Greater/Perfect Body are NOT Ring essences; Insulation/Thawing/Grounding are 31-35%;
        #    Infinite rolls str/dex/int (25-27, i55); Swift Alloy i45; Breach i72 fractured; Mind/Hysteria/Alloys present
        self.assertNotIn("Greater Essence of the Body", self.pool.essences)
        self.assertNotIn("Perfect Essence of the Body", self.pool.essences)
        self.assertIn("Essence of the Body", self.pool.essences)
        self.assertEqual(self.pool.essences["Greater Essence of Insulation"]["lo"], 31)
        self.assertEqual(self.pool.essences["Greater Essence of Insulation"]["hi"], 35)
        self.assertEqual(self.pool.essences["Greater Essence of the Infinite"]["outcomes"], ["str", "dex", "int"])
        self.assertEqual(self.pool.essences["Swift Alloy"]["ilvl"], 45)
        self.assertTrue(self.pool.essences["Essence of the Breach"]["fractured"])
        self.assertEqual(self.pool.essences["Essence of the Breach"]["ilvl"], 72)
        for nm in ("Perfect Essence of the Mind", "Essence of Hysteria", "Runic Alloy", "Sovereign Alloy"):
            self.assertIn(nm, self.pool.essences)

        # Multi-outcome Greater Essence of the Infinite rolls str, dex, or int cleanly
        it_inf = Item("Gold Ring", 82, self.pool)
        it_inf.rarity = "magic"
        it_inf.mods.append(Mod("str", "suffix", 1, 74, 32, "+# Str"))
        cr = Crafter({"start": {"base": "Gold Ring", "ilvl": 82}}, self.pool, None, self.prices, rng=random.Random(3))
        self.assertTrue(cr.op_essence(it_inf, {"name": "Greater Essence of the Infinite"}))
        added_attr = [m for m in it_inf.mods if m.crafted][0]
        self.assertIn(added_attr.family, ("dex", "int"))
        self.assertTrue(25 <= added_attr.value <= 27)

        # 3. Ring Desecrated & Bloodmarks & Special Bases
        self.assertEqual(self.pool.desecrated["ulaman"]["prefix"][1][2:4], [20, 30])
        self.assertEqual(self.pool.desecrated["amanamu"]["prefix"][2][2:4], [20, 30])
        self.assertEqual(self.pool.desecrated["kurgal"]["prefix"][1][2:4], [20, 30])
        self.assertEqual(len(self.pool.raw["bloodmarks"]), 5)
        self.assertEqual(Item("Gloam Ring", 82, self.pool).max_affixes("rare"), (2, 4))
        self.assertEqual(Item("Penumbra Ring", 82, self.pool).max_affixes("rare"), (5, 1))
        self.assertEqual(Item("Tenebrous Ring", 82, self.pool).max_affixes("rare"), (1, 5))
        self.assertEqual(Item("Refined Breach Ring", 82, self.pool).max_quality, 45)

    def test_patch_1_0_1_forgemark_bounds_sanguar_upgrade_and_multi_veil_bloodvial(self):
        """ConquerorsCurrencyTypes.datc64: Base Forgemark max_ilvl=64, Sanguar upgrade max_ilvl=35 (+1 tier),
        slot guards, Desecrated-tag reset, multi-veil Forgemark+Bloodvial reveal, Amulet Rithva/Sevira tag separation, Jewels."""
        from poe2_craftsim import FORGEMARK_RULES, is_bloodvial_eligible, is_forgemark_eligible

        self.assertEqual(FORGEMARK_RULES["Scarlet Hide"]["max_ilvl"], 64)
        self.assertEqual(FORGEMARK_RULES["Sanguar Oil"]["max_ilvl"], 35)
        self.assertTrue(is_forgemark_eligible("Auric Gold", "Gold Ring"))
        self.assertFalse(is_forgemark_eligible("Incurable Hide", "Gold Ring"))
        self.assertTrue(is_forgemark_eligible("Incurable Hide", "Heavy Belt"))
        self.assertTrue(is_forgemark_eligible("Raw Bloodstone", "Ruby Jewel"))
        self.assertTrue(is_bloodvial_eligible("Bloodstone of Sevira", "Sapphire Jewel"))

        prices = {
            "Vermilion Gold": 2.0, "Auric Gold": 55.0, "Eternal Gold": 350.0,
            "Sanguar Oil": 15.0, "Bloodvial of Rithva": 50.0, "Bloodvial of Sevira": 60.0,
        }
        cr = Crafter({"start": {"base": "Gold Ring", "ilvl": 82}}, self.pool, None, prices, rng=random.Random(19))

        # 1. Base Forgemark (Vermilion Gold) rejected on ilvl 82, accepted on ilvl 64; Hide rejected on Ring
        it82 = Item("Gold Ring", 82, self.pool)
        it82.rarity = "rare"
        it82.mods.append(Mod("life", "prefix", 3, 38, 85, "Life"))
        self.assertFalse(cr.op_forgemark(it82, {"name": "Vermilion Gold"}))
        self.assertFalse(cr.op_forgemark(it82, {"name": "Incurable Hide"}))
        self.assertEqual(it82.cost, 0.0)

        it64 = Item("Gold Ring", 64, self.pool)
        it64.rarity = "rare"
        it64.mods.append(Mod("life", "prefix", 3, 38, 85, "Life"))
        self.assertTrue(cr.op_forgemark(it64, {"name": "Vermilion Gold"}))
        self.assertTrue(it64.has_fractured())

        # 2. Sanguar Oil (Upgrading Forgemark) requires ilvl <= 35, upgrades chosen mod +1 tier (even above ilvl 35!) and fractures
        self.assertFalse(cr.op_forgemark(it82, {"name": "Sanguar Oil"}))
        it35 = Item("Gold Ring", 35, self.pool)
        it35.rarity = "rare"
        it35.mods.append(Mod("life", "prefix", 4, 33, 65, "+# to maximum Life"))
        self.assertTrue(cr.op_forgemark(it35, {"name": "Sanguar Oil", "target_family": "life"}))
        up_mod = next(m for m in it35.mods if m.family == "life")
        self.assertEqual(up_mod.tier, 3)
        self.assertEqual(up_mod.ilvl, 38)  # upgraded past ilvl 35 cap!
        self.assertTrue(up_mod.fractured)

        # 3. Forgemark veiling a revealed Desecrated mod clears the Desecrated tag; multi-veil Forgemark + Bloodvial reveal together!
        it_mv = Item("Gold Ring", 82, self.pool)
        it_mv.rarity = "rare"
        it_mv.mods.append(Mod("life", "prefix", 2, 46, 110, "Life", desecrated=True))
        it_mv.mods.append(Mod("fire_res", "suffix", 1, 82, 42, "Fire"))
        it_mv.mods.append(Mod("cold_res", "suffix", 2, 71, 38, "Cold"))
        self.assertTrue(it_mv.has_desecrated())
        self.assertTrue(cr.op_forgemark(it_mv, {"name": "Auric Gold", "target_family": "life", "unrevealed_only": True}))
        self.assertFalse(it_mv.has_desecrated())  # Desecrated tag cleared!
        self.assertTrue(cr.op_bloodvial(it_mv, {"name": "Bloodvial of Rithva", "target_family": "cold_res", "unrevealed_only": True}))
        # Second Bloodvial blocked (max 1 Bloodmark per item)
        self.assertFalse(cr.op_bloodvial(it_mv, {"name": "Bloodvial of Rithva", "target_family": "fire_res", "unrevealed_only": True}))
        self.assertTrue(cr.op_reveal_forgemark(it_mv, {}))
        self.assertEqual(len([m for m in it_mv.mods if m.fractured]), 2)
        self.assertTrue(any("conquerors_maraketh_mod" in m.tags for m in it_mv.mods))

        # 4. Amulet Bloodvial tag filtering: Rithva rolls ONLY maraketh, Sevira rolls ONLY vampire
        am_pool = Pool({
            "prefixes": [],
            "suffixes": [{"family": "fire_res", "text": "+#% Fire", "tags": ["fire"], "tiers": [[1, 82, 41, 45, 1000]]}],
            "bloodmarks": [
                {"side": "suffix", "ilvl": 65, "weight": 1, "family": "bm_rithva", "text": "Rithva Mod", "lo": 5, "hi": 10, "tags": ["conquerors_maraketh_mod"]},
                {"side": "suffix", "ilvl": 65, "weight": 1, "family": "bm_sevira", "text": "Sevira Mod", "lo": 1, "hi": 1, "tags": ["conquerors_vampire_mod"]},
            ],
        })
        cr_am = Crafter({"start": {"base": "Solar Amulet", "ilvl": 82}}, am_pool, None, prices, rng=random.Random(1))
        it_r = Item("Solar Amulet", 82, am_pool)
        it_r.rarity = "rare"
        it_r.mods.append(Mod("fire_res", "suffix", 1, 82, 42, "Fire"))
        self.assertTrue(cr_am.op_bloodvial(it_r, {"name": "Bloodvial of Rithva"}))
        self.assertEqual(it_r.mods[0].family, "bm_rithva")

        it_s = Item("Solar Amulet", 82, am_pool)
        it_s.rarity = "rare"
        it_s.mods.append(Mod("fire_res", "suffix", 1, 82, 42, "Fire"))
        self.assertTrue(cr_am.op_bloodvial(it_s, {"name": "Bloodvial of Sevira"}))
        self.assertEqual(it_s.mods[0].family, "bm_sevira")

    def test_patch_1_0_1_flux_crafted_guard_gnawed_lord_and_catalysts_and_special_bases(self):
        """op_flux ignores crafted resists & uses exact 8->6 tier map; Gnawed blocks Lord Omens; 13 Jewellery + 13 Refined Catalysts; Lament/Jewel caps & Astrid's Creativity."""
        from poe2_craftsim import REFINED_CATALYST_TAG_MAP, classify_item_slot
        from poe2_craftsim.exact import _slot_craft_rules
        from poe2_craftsim.model import CATALYST_TAG_MAP

        # 1. All 13 Jewellery + 13 Refined Catalysts (incl. Necrotic -> minion)
        self.assertEqual(len(CATALYST_TAG_MAP), 13)
        self.assertEqual(CATALYST_TAG_MAP["Necrotic Catalyst"], "minion")
        self.assertEqual(len(REFINED_CATALYST_TAG_MAP), 13)
        self.assertEqual(REFINED_CATALYST_TAG_MAP["Refined Necrotic Catalyst"], "minion")
        parsed_min = parse_item_text("Rarity: Rare\nTest\nGold Ring\n--------\nQuality (Minion Modifiers): +20%\nItem Level: 82\n", self.pool)
        self.assertEqual(parsed_min.quality_tag, "minion")

        # 2. op_flux ignores (crafted) resists & maps Ele Res T4/T5->Chaos T3 and T2/T3->Chaos T2
        cr = Crafter({"start": {"base": "Gold Ring", "ilvl": 82}}, self.pool, None, {"Void Flux": 17.0, "Gnawed Collarbone": 2.0, "Omen of the Sovereign": 5.0}, rng=random.Random(1))
        it_crafted = Item("Gold Ring", 82, self.pool)
        it_crafted.rarity = "rare"
        it_crafted.mods.append(Mod("fire_res", "suffix", 3, 60, 33, "+#% Fire", crafted=True))
        self.assertFalse(cr.op_flux(it_crafted, {"name": "Void Flux"}))
        self.assertEqual(it_crafted.cost, 0.0)

        for ele_tier, expected_chaos_tier in ((1, 1), (2, 2), (3, 2), (4, 3), (5, 3), (6, 4), (7, 5), (8, 6)):
            it_f = Item("Gold Ring", 82, self.pool)
            it_f.rarity = "rare"
            cr.add_specified(it_f, {"family": "fire_res", "tiers": [ele_tier]})
            self.assertTrue(cr.op_flux(it_f, {"name": "Void Flux"}))
            self.assertEqual(it_f.mods[0].tier, expected_chaos_tier, f"Ele T{ele_tier}")

        # 3. Gnawed bone blocks Abyssal Lord Omens (AbyssBenchTicketTypes.datc64 allows_lord_omens=False)
        it_gn = Item("Gold Ring", 60, self.pool)
        it_gn.rarity = "rare"
        self.assertFalse(cr.op_desecrate(it_gn, {"bone": "Gnawed Collarbone", "side": "suffix", "pool": "ulaman", "pool_omen": "Omen of the Sovereign"}))

        # 4. Special base caps: Lament Amulet (2P/3S), Jewels (2P/2S, Preserved Cranium, no Catalysts/Lords), Astrid's Creativity (max_crafted=2)
        self.assertEqual(Item("Lament Amulet", 82, self.pool).max_affixes("rare"), (2, 3))
        self.assertEqual(classify_item_slot("Ruby Ring"), "ring")
        self.assertEqual(classify_item_slot("Ruby Jewel"), "jewel")
        self.assertEqual(classify_item_slot("Time-Lost Diamond"), "jewel")
        self.assertEqual(Item("Ruby Jewel", 82, self.pool).max_affixes("rare"), (2, 2))
        self.assertEqual(_slot_craft_rules("Sapphire Jewel"), (False, "Preserved Cranium", "Ancient Cranium", False))
        it_astrid = Item("Gold Ring", 82, self.pool)
        it_astrid.rarity = "rare"
        it_astrid.max_crafted = 2
        it_astrid.mods.append(Mod("life", "prefix", 0, 38, 90, "Life", crafted=True))
        self.assertFalse(it_astrid.has_crafted())
        it_astrid.mods.append(Mod("fire_res", "suffix", 0, 60, 33, "Fire", crafted=True))
        self.assertTrue(it_astrid.has_crafted())

    def test_patch_1_0_1_poe2db_per_tier_tags_double_scale_guard_and_flat_bounds(self):
        """CS-002: poe2db_slot_to_pool_dict preserves exact per-tier ImplicitTags (incl. empty []), normalizes defences->defence,
        preserves Desecrated lord factions, parses single+range flat damage, handles multi-outcome Essences & Breach self-fracture,
        maps Sceptre Puppet Master, and never double-scales already-reconciled 1.0.1 weights."""
        from poe2_craftsim import apply_patch_1_0_1_adjustments, poe2db_slot_to_pool_dict
        from poe2_craftsim.poe2db import _parse_bounds

        # 1. Single-number + range flat damage average (`Adds 1 to (4—6)` -> avg `(2, 4)`)
        self.assertEqual(_parse_bounds("Adds 1 to (4\u20146) Lightning Damage to Attacks"), (2, 4))
        self.assertEqual(_parse_bounds("Adds (25\u201429) to (37\u201445) Fire Damage to Attacks"), (31, 37))

        # 2. Amulet per-tier tags (even empty `[]` on +Projectile/+Trap!), Ring already-1.0.1 weight double-scale guard
        amulet_reconciled = {
            "prefix": [
                {"family": "IncreasedEvasionRating", "tags": ["defences", "evasion"], "tiers": [
                    {"ilvl": 70, "weight": 1000, "str": "+(203\u2014233) to Evasion Rating"},
                ]},
            ],
            "suffix": [
                {"family": "IncreaseSocketedGemLevel", "tags": ["caster", "gem"], "tiers": [
                    {"ilvl": 75, "weight": 50, "str": "+3 to Level of all Spell Skills", "tags": ["caster", "gem"]},
                    {"ilvl": 75, "weight": 50, "str": "+3 to Level of all Minion Skills", "tags": ["minion", "gem"]},
                    {"ilvl": 75, "weight": 50, "str": "+3 to Level of all Melee Skills", "tags": ["attack"]},
                    {"ilvl": 75, "weight": 50, "str": "+3 to Level of all Projectile Skills", "tags": []},
                    {"ilvl": 75, "weight": 50, "str": "+3 to Level of all Trap Skills", "tags": []},
                ]},
                {"family": "IncreasedCastSpeed", "tags": ["caster", "speed"], "tiers": [
                    {"ilvl": 66, "weight": 1000, "weight_source": "craftofexile_patch_1_0_1_plus25pct", "str": "(21\u201424)% increased Cast Speed"},
                ]},
                {"family": "LifeRegeneration", "tags": ["life"], "tiers": [
                    {"ilvl": 75, "weight": 800, "weight_source": "poe2db_patch_1_0_1_minus20pct", "str": "(29.1\u201433) Life Regeneration per second"},
                ]},
            ],
            "desecrated_suffix": [
                {"ilvl": 65, "weight": 1, "weight_known": False, "lord": "of Ulaman", "tags": ["ulaman_mod", "speed"], "family": "IncreasedSpeed", "str": "(3\u20146)% increased Skill Speed"},
                {"ilvl": 65, "weight": 1, "weight_known": False, "lord": "of Kurgal", "tags": ["kurgal_mod"], "family": "CooldownRecovery", "str": "(8\u201412)% increased Cooldown Recovery Rate"},
            ],
            "essence": [
                {"gen": "prefix", "name": "Essence of the Breach", "ilvl": 72, "str": "+20% to Maximum Quality", "tags": []},
                {"gen": "suffix", "name": "Greater Essence of the Infinite", "family": "Strength", "ilvl": 55, "str": "+(25\u201427) to Strength, Dexterity or Intelligence", "tags": ["attribute"]},
                {"gen": "suffix", "name": "Greater Essence of the Infinite", "family": "Dexterity", "ilvl": 55, "str": "+(25\u201427) to Strength, Dexterity or Intelligence", "tags": ["attribute"]},
                {"gen": "suffix", "name": "Greater Essence of the Infinite", "family": "Intelligence", "ilvl": 55, "str": "+(25\u201427) to Strength, Dexterity or Intelligence", "tags": ["attribute"]},
            ],
        }
        am_dict = poe2db_slot_to_pool_dict(amulet_reconciled, "Amulet", apply_1_0_1=True)
        # Double-scale guard: calling apply_patch_1_0_1_adjustments again (even without flag) MUST NOT rescale 1000/800!
        am_no_flag = dict(am_dict)
        am_no_flag.pop("_patch_1_0_1_applied", None)
        am_again = apply_patch_1_0_1_adjustments(am_no_flag, "Amulet")
        ap = Pool(am_again)
        self.assertEqual(ap.find_family("cast_speed")[1]["tiers"][0][4], 1000)
        self.assertEqual(ap.find_family("life_regen")[1]["tiers"][0][4], 800)
        # Exact per-tier tags preserved (including empty [] on Projectile & Trap!)
        self.assertEqual(ap.family_tags("gem_level_spell"), {"caster", "gem"})
        self.assertEqual(ap.family_tags("gem_level_minion"), {"minion", "gem"})
        self.assertEqual(ap.family_tags("gem_level_melee"), {"attack"})
        self.assertEqual(ap.family_tags("gem_level_projectile"), set())
        self.assertEqual(ap.family_tags("gem_level_trap"), set())
        # `defences` normalized to `defence` for Carapace Catalyst
        self.assertIn("defence", ap.family_tags("increasedevasionrating"))
        # Desecrated lord factions preserved
        self.assertEqual(len(ap.desecrated["ulaman"]["suffix"]), 1)
        self.assertEqual(len(ap.desecrated["kurgal"]["suffix"]), 1)
        # Essence of the Breach & multi-outcome Essence of the Infinite
        self.assertTrue(ap.essences["Essence of the Breach"]["fractured"])
        self.assertEqual(ap.essences["Essence of the Breach"]["max_quality_bonus"], 20)
        self.assertEqual(ap.essences["Greater Essence of the Infinite"]["outcomes"], ["strength", "dexterity", "intelligence"])

        # 3. Ring already-reconciled weights (750/1250/800) never double-scaled even without _patch_1_0_1_applied flag
        ring_already = {
            "slot": "Ring",
            "prefixes": [{"family": "fire_pct", "text": "#% Fire", "tags": ["fire", "elemental"], "tiers": [[1, 75, 35, 40, 750]]}],
            "suffixes": [
                {"family": "cast_speed", "text": "#% Cast", "tags": ["caster", "speed"], "tiers": [[1, 60, 19, 20, 1250]]},
                {"family": "life_regen", "text": "# Regen", "tags": ["life"], "tiers": [[1, 47, 13, 18, 800]]},
            ],
        }
        r_after = apply_patch_1_0_1_adjustments(ring_already, "Ring")
        self.assertEqual(r_after["prefixes"][0]["tiers"][0][4], 750)
        self.assertEqual(r_after["suffixes"][0]["tiers"][0][4], 1250)
        self.assertEqual(r_after["suffixes"][1]["tiers"][0][4], 800)

        # 4. Sceptre Puppet Master canonical family mapping
        sceptre_slot = {
            "prefix": [],
            "suffix": [{"family": "MinionGainPuppetMasterOnCommand", "tags": ["minion"], "tiers": [
                {"ilvl": 55, "weight": 1, "str": "(20\u201435)% chance to gain Puppet Master on Command Skill"},
                {"ilvl": 75, "weight": 1, "str": "(36\u201450)% chance to gain Puppet Master on Command Skill"},
            ]}],
        }
        sp = Pool(poe2db_slot_to_pool_dict(sceptre_slot, "Sceptre"))
        self.assertEqual(sp.find_family("puppet_master_chance")[0], "suffix")
        self.assertEqual(len(sp.find_family("puppet_master_chance")[1]["tiers"]), 2)


if __name__ == "__main__":
    unittest.main()
