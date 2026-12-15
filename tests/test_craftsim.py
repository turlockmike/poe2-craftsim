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
        # 1. Em-dash range preserved (lo < hi, not collapsed to lo == hi)
        _, life_fam = pool.find_family("life")
        self.assertEqual(life_fam["tiers"][0][2:4], [120, 139])
        # 2. IncreaseSocketedGemLevel cleanly split into separate canonical families
        self.assertEqual(pool.find_family("gem_level_minion")[0], "prefix")
        self.assertEqual(pool.find_family("gem_level_spell")[0], "prefix")
        self.assertEqual(len(pool.find_family("gem_level_minion")[1]["tiers"]), 2)
        # 3. Essences resolve canonical family and Greater does NOT set crafted=True
        self.assertEqual(pool.essences["Greater Essence of the Body"]["family"], "life")
        self.assertFalse(pool.essences["Greater Essence of the Body"]["crafted"])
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


if __name__ == "__main__":
    unittest.main()
