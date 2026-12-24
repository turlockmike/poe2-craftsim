"""Rules that changed in patch 1.0.1."""
import random
import unittest

from poe2_craftsim.exact import (
    compare_next_actions,
)
from poe2_craftsim.model import (
    Item,
    Mod,
    Pool,
)
from poe2_craftsim.ops import Crafter
from support import RingPoolTestCase


class Patch101Tests(RingPoolTestCase):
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
        from poe2_craftsim.odds import _slot_craft_rules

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
        """1.0.1: Sanguar/Bloodbound Essences recognized; ALL Essences (incl. Greater) stamp {Crafted} & enforce 1/1 cap; Abyssal Echoes always paid upfront."""
        from poe2_craftsim import SANGUAR_ESSENCES, poe2db_slot_to_pool_dict

        self.assertIn("Essence of the Sanguar", SANGUAR_ESSENCES)
        self.assertIn("Bloodbound Essence", SANGUAR_ESSENCES)
        for nm in ("Essence of the Sanguar", "Bloodbound Essence"):
            self.assertTrue(SANGUAR_ESSENCES[nm]["replaces"])
            self.assertTrue(SANGUAR_ESSENCES[nm]["crafted"])

        # 1. poe2db_slot_to_pool_dict flags Sanguar Essences as replaces=True & crafted=True, and Greater Essence as crafted=True
        sample = {
            "prefix": [{"family": "IncreasedLife", "tiers": [{"ilvl": 74, "weight": 1000, "str": "+(100—119) to maximum Life"}]}],
            "suffix": [{"family": "FireResistance", "tiers": [{"ilvl": 74, "weight": 1000, "str": "+(41—45)% to Fire Resistance"}]}],
            "essence": [
                {"gen": "prefix", "name": "Greater Essence of the Body", "str": "+(80—99) to maximum Life", "ilvl": 65},
                {"gen": "suffix", "name": "Essence of the Sanguar", "str": "+(20—25)% to Fire Resistance", "ilvl": 75},
                {"gen": "suffix", "name": "Bloodbound Essence", "str": "+(20—25)% to Cold Resistance", "ilvl": 75},
            ],
        }
        p = Pool(poe2db_slot_to_pool_dict(sample, "Ring"))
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
        cr = Crafter({"start": {"base": "Gold Ring", "ilvl": 82}}, p, None, prices, rng=random.Random(5))
        it = Item("Gold Ring", 82, p)
        it.rarity = "magic"
        it.mods.append(Mod("fire_res", "suffix", 1, 74, 42, "Fire Res"))
        self.assertTrue(cr.op_essence(it, {"name": "Greater Essence of the Body"}))
        self.assertTrue(it.has_crafted())
        self.assertEqual(it.rarity, "rare")
        # Attempting a second Essence (Sanguar) MUST fail without charging cost
        cost_before = it.cost
        self.assertFalse(cr.op_essence(it, {"name": "Essence of the Sanguar"}))
        self.assertEqual(it.cost, cost_before)

        # On a clean Rare (no crafted mod), Essence of the Sanguar / Bloodbound Essence swaps a mod and stamps crafted=True
        it_clean = Item("Gold Ring", 82, p)
        it_clean.rarity = "rare"
        it_clean.mods.append(Mod("life", "prefix", 1, 74, 110, "Life"))
        self.assertTrue(cr.op_essence(it_clean, {"name": "Bloodbound Essence"}))
        self.assertTrue(it_clean.has_crafted())
        self.assertIn("cold_res", it_clean.families())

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


if __name__ == "__main__":
    unittest.main()
