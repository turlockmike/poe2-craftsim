"""Exact odds and the MDP solver, checked against Monte Carlo."""
import os
import random
import unittest

import _bootstrap  # noqa: F401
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
    load_json,
)
from poe2_craftsim.ops import Crafter
from poe2_craftsim.well import draw_offer
from support import ROOT, RingPoolTestCase


class ExactOddsTests(RingPoolTestCase):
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
        hits = sum(1 for _ in range(trials) if any(is_hit(o) for o in draw_offer(entries, k=3, rng=rng)))
        self.assertAlmostEqual(p_exact, hits / trials, delta=0.015)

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

    def test_tier_order_consistency_and_representative_item(self):
        """T1 is consistently at tiers[-1] across ring_pool & poe2db pools, and _make_representative_item always picks T1 for hits and worst tier for junk regardless of input tier ordering."""
        from poe2_craftsim import Pool, TargetMod, poe2db_slot_to_pool_dict
        from poe2_craftsim.mdp import _make_representative_item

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

    def test_mdp_uses_the_slot_counts_of_the_base(self):
        """A Rare jewel has 2 prefixes and 2 suffixes, so no state may hold more."""
        spec = {
            "name": "jewel", "base": "Ruby", "ilvl": 82, "base_cost": 10, "start_rarity": "rare", "start_hits": [0],
            "targets": [
                {"label": "Life", "side": "prefix", "families": ["life"], "max_tier": 0},
                {"label": "Fire", "side": "suffix", "families": ["fire_res"], "max_tier": 0},
            ],
            "allow_desecrate": False,
        }
        jewel, ring = (
            solve_mdp({**spec, "base": base}, self.pool, self.prices, mc_rollouts=0, seed=1) for base in ("Ruby", "Gold Ring"))
        junk = [[tuple(int(n[0]) for n in row["state"].split("junk ")[1].split("/")) for row in res["policy"] if "junk" in row["state"]]
                for res in (jewel, ring)]
        self.assertTrue(junk[0])
        self.assertLessEqual(max(p for p, _ in junk[0]), 2)
        self.assertLessEqual(max(s for _, s in junk[0]), 2)
        self.assertNotEqual(jewel["expected_cost_ex"], ring["expected_cost_ex"])


if __name__ == "__main__":
    unittest.main()
