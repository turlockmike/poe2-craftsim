"""Rules for each crafting currency."""
import os
import random
import unittest

import _bootstrap  # noqa: F401
from poe2_craftsim.exact import (
    exact_add_distribution,
)
from poe2_craftsim.model import (
    Item,
    Mod,
    catalyst_factor,
    catalyst_gain,
    catalyst_scaled,
    load_json,
)
from poe2_craftsim.ops import Crafter
from support import ROOT, RingPoolTestCase


class MechanicsTests(RingPoolTestCase):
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

    def test_corrupted_items_cannot_be_annulled(self):
        crafter = Crafter({}, self.pool, None, {})
        for op, step in ((crafter.op_annul, {}), (crafter.op_whittle, {"mode": "annul"})):
            it = Item("Gold Ring", 82, self.pool)
            it.rarity, it.corrupted = "rare", True
            it.mods = [Mod("life", "prefix", 1, 54, 120, "+# to maximum Life")]
            self.assertFalse(op(it, step))
            self.assertEqual((it.nmods(), it.cost), (1, 0.0))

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

    def test_poe2_1_0_flux_swap_and_guards(self):
        """Blazing/Void Flux preserve relative tier, pay flux cost, and respect fractured & duplicate guards."""
        import random

        from poe2_craftsim import Crafter, Item, Pool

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


if __name__ == "__main__":
    unittest.main()
