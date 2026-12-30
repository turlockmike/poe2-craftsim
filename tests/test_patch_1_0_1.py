"""Rules that changed in patch 1.0.1."""
import random
import unittest

import _bootstrap  # noqa: F401
from poe2_craftsim.exact import (
    compare_next_actions,
)
from poe2_craftsim.model import (
    Item,
    Mod,
    Pool,
    parse_item_text,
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
        from poe2_craftsim.model import CATALYST_TAG_MAP
        from poe2_craftsim.odds import _slot_craft_rules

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

    def test_patch_1_0_1_reforging_bench_3_option_forgemark_and_bloodvial_reveals(self):
        """1.0.1: Forgemark & Bloodvial reveals draw up to 3 distinct mod-group options without replacement:
        Komaki 2-mod Sceptre = 100%, Eldra 3-mod Focus = 100%, N>3 matches exact 3-choice odds, and stacked reveals exclude already-revealed families."""
        from poe2_craftsim.well import exact_desecrate_hit_prob

        # 1. Bloodvial of Komaki on Sceptre (2 mods) -> both shown = 100% hit rate for either preferred mod!
        sceptre_pool = Pool({
            "prefixes": [],
            "suffixes": [{"family": "fire_res", "text": "+#% Fire", "tags": ["fire"], "tiers": [[1, 70, 30, 40, 1000]]}],
            "bloodmarks": [
                {"side": "suffix", "ilvl": 65, "weight": 1, "family": "bm_puppeteer", "text": "Puppeteer Effect #%", "lo": 20, "hi": 30, "tags": ["conquerors_karui_mod"]},
                {"side": "suffix", "ilvl": 65, "weight": 1, "family": "bm_allies_rage", "text": "Allies Gain # Rage", "lo": 3, "hi": 3, "tags": ["conquerors_karui_mod"]},
            ],
        })
        prices = {
            "Bloodvial of Komaki": 35.0,
            "Bloodvial of Eldra": 40.0,
            "Bloodvial of Rithva": 50.0,
            "Auric Gold": 55.0,
            "Vermilion Gold": 5.0,
        }
        for target in ("bm_puppeteer", "bm_allies_rage"):
            for seed in range(25):
                cr = Crafter({}, sceptre_pool, None, prices, rng=random.Random(seed))
                it = Item("Omen Sceptre", 82, sceptre_pool)
                it.rarity = "rare"
                it.mods.append(Mod("fire_res", "suffix", 1, 70, 35, "Fire"))
                self.assertTrue(cr.op_bloodvial(it, {"name": "Bloodvial of Komaki", "prefer": [target]}))
                self.assertEqual(it.mods[0].family, target)
                self.assertTrue(it.mods[0].fractured)
                # All 2 mods are guaranteed shown in 3 choices -> weights do not affect which mods appear.
                self.assertNotIn("hidden_weights", cr.estimates)

        # 2. Bloodvial of Eldra on Focus (3 mods) -> all 3 shown = 100% hit rate for any preferred mod!
        focus_pool = Pool({
            "prefixes": [],
            "suffixes": [{"family": "fire_res", "text": "+#% Fire", "tags": ["fire"], "tiers": [[1, 70, 30, 40, 1000]]}],
            "bloodmarks": [
                {"side": "suffix", "ilvl": 65, "weight": 1, "family": f"bm_focus_{i}", "text": f"Focus BM {i} #", "lo": 5, "hi": 10, "tags": ["conquerors_ezomyte_mod"]}
                for i in range(3)
            ],
        })
        for target in ("bm_focus_0", "bm_focus_1", "bm_focus_2"):
            for seed in range(25):
                cr = Crafter({}, focus_pool, None, prices, rng=random.Random(seed))
                it = Item("Tasalian Focus", 82, focus_pool)
                it.rarity = "rare"
                it.mods.append(Mod("fire_res", "suffix", 1, 70, 35, "Fire"))
                self.assertTrue(cr.op_bloodvial(it, {"name": "Bloodvial of Eldra", "prefer": [target]}))
                self.assertEqual(it.mods[0].family, target)
                self.assertNotIn("hidden_weights", cr.estimates)

        # 3. N > 3 Bloodmark pool (Ring Rithva has 5 equal-weight Bloodmarks -> exact 3/5 = 60%, NOT 1/5 = 20%!)
        ring_bms = self.pool.raw["bloodmarks"]
        self.assertEqual(len(ring_bms), 5)
        target_bm = ring_bms[0]["family"]
        rng = random.Random(101)
        cr_bm = Crafter({}, self.pool, None, prices, rng=rng)
        trials = 2500
        hits = 0
        for _ in range(trials):
            it = Item("Gold Ring", 82, self.pool)
            it.rarity = "rare"
            it.mods.append(Mod("fire_res", "suffix", 1, 70, 35, "Fire"))
            self.assertTrue(cr_bm.op_bloodvial(it, {"name": "Bloodvial of Rithva", "prefer": [target_bm]}))
            hits += any(m.family == target_bm for m in it.mods)
        self.assertAlmostEqual(hits / trials, 3.0 / 5.0, delta=0.03)
        self.assertIn("hidden_weights", cr_bm.estimates)

        # 4. N > 3 Forgemark pool matches exact 3-option without-replacement odds (NOT single-draw odds!)
        fm_pool = Pool({
            "prefixes": [
                {"family": f"p{i}", "group": f"G{i}", "text": f"P{i} #", "tags": [], "tiers": [[1, 50, 10, 20, w]]}
                for i, w in enumerate((100, 200, 300, 400, 500))
            ],
            "suffixes": [
                {"family": "s0", "group": "S0", "text": "S0 #", "tags": [], "tiers": [[1, 50, 10, 20, 1000]]},
            ],
        })
        entries = [
            {"family": f"p{i}", "group": f"G{i}", "weight": float(w), "tier": 1}
            for i, w in enumerate((100, 200, 300, 400, 500))
        ]
        exact_p0 = exact_desecrate_hit_prob(entries, lambda e: e["family"] == "p0", k=3, echoes=0)
        single_p0 = 100.0 / 1500.0
        self.assertGreater(exact_p0, single_p0 * 3.0)  # 3-option choice is dramatically higher than single-draw

        cr_fm = Crafter({}, fm_pool, None, prices, rng=random.Random(202))
        fm_hits = 0
        for _ in range(3000):
            it = Item("Gold Ring", 82, fm_pool)
            it.rarity = "rare"
            it.mods.append(Mod("p4", "prefix", 1, 50, 15, "P4"))
            self.assertTrue(cr_fm.op_forgemark(it, {"name": "Auric Gold", "target_family": "p4", "prefer": ["p0"]}))
            fm_hits += any(m.family == "p0" and m.fractured for m in it.mods)
        self.assertAlmostEqual(fm_hits / 3000, exact_p0, delta=0.025)

        # 5. Stacked multi-Forgemark reveal resolves each veil via 3-option distinct-family reveal,
        #    excluding families already revealed by earlier veils, and preserves base Forgemark min_ilvl=0!
        for seed in range(25):
            cr_st = Crafter({}, fm_pool, None, prices, rng=random.Random(seed))
            it_st = Item("Gold Ring", 82, fm_pool)
            it_st.rarity = "rare"
            it_st.mods.append(Mod("p2", "prefix", 1, 50, 15, "P2"))
            it_st.mods.append(Mod("p3", "prefix", 1, 50, 15, "P3"))
            it_st.mods.append(Mod("p4", "prefix", 1, 50, 15, "P4"))
            self.assertTrue(cr_st.op_forgemark(it_st, {"name": "Auric Gold", "target_family": "p3", "unrevealed_only": True}))
            self.assertTrue(cr_st.op_forgemark(it_st, {"name": "Auric Gold", "target_family": "p4", "unrevealed_only": True}))
            # 4 eligible families remain (p0, p1, p3, p4; p2 is still on item). Preferring p0 then p1 hits p0/p1 cleanly with no duplicates!
            self.assertTrue(cr_st.op_reveal_forgemark(it_st, {"prefer": ["p0", "p1"]}))
            fams = [m.family for m in it_st.mods]
            self.assertEqual(len(fams), len(set(fams)))
            self.assertEqual(len([m for m in it_st.mods if m.fractured]), 2)

        # Base Forgemark (Vermilion Gold, min_ilvl=0) deferred reveal keeps min_ilvl=0 (does NOT force 35)
        low_pool = Pool({
            "prefixes": [
                {"family": "low_p", "text": "Low #", "tags": [], "tiers": [[2, 10, 1, 5, 1000], [1, 40, 10, 15, 1000]]},
                {"family": "other_p", "text": "Other #", "tags": [], "tiers": [[1, 10, 1, 5, 1000]]},
            ],
            "suffixes": [],
        })
        saw_low_tier = False
        for seed in range(30):
            cr_low = Crafter({}, low_pool, None, prices, rng=random.Random(seed))
            it_low = Item("Gold Ring", 60, low_pool)
            it_low.rarity = "rare"
            it_low.mods.append(Mod("other_p", "prefix", 1, 10, 3, "Other"))
            self.assertTrue(cr_low.op_forgemark(it_low, {"name": "Vermilion Gold", "unrevealed_only": True}))
            self.assertTrue(cr_low.op_reveal_forgemark(it_low, {"prefer": ["low_p"]}))
            if any(m.family == "low_p" and m.tier == 2 for m in it_low.mods):
                saw_low_tier = True
                break
        self.assertTrue(saw_low_tier)

    def test_patch_1_0_1_sevira_ilvl65_fracture_guards_and_catalyst_slot_separation(self):
        """1.0.1 legality gates: Bloodvial of Sevira min_ilvl=65 (blocked at 64); op_fracture blocked on Jewels
        and unrevealed Forgemark/Bloodmark; op_catalyst enforces Refined=Jewels ONLY & standard=Rings/Amulets ONLY."""
        from poe2_craftsim import BLOODVIAL_RULES

        # 1. Bloodvial of Sevira: min_ilvl=65 (drop_level=75) -> allowed at 65 on Amulet & Belt, blocked at 64!
        self.assertEqual(BLOODVIAL_RULES["Bloodvial of Sevira"]["min_ilvl"], 65)
        bm_pool = Pool({
            "prefixes": [
                {"family": "life", "text": "+# Life", "tags": ["life"], "tiers": [[1, 50, 80, 99, 1000]]},
                {"family": "mana", "text": "+# Mana", "tags": ["mana"], "tiers": [[1, 50, 60, 79, 1000]]},
            ],
            "suffixes": [
                {"family": "fire_res", "text": "+#% Fire", "tags": ["fire"], "tiers": [[1, 50, 30, 40, 1000]]},
                {"family": "cold_res", "text": "+#% Cold", "tags": ["cold"], "tiers": [[1, 50, 30, 40, 1000]]},
            ],
            "bloodmarks": [
                {"side": "suffix", "ilvl": 65, "weight": 1, "family": "bm_vamp", "text": "Vampire Mod #", "lo": 5, "hi": 10, "tags": ["conquerors_vampire_mod"]},
            ],
        })
        prices = {
            "Bloodvial of Sevira": 60.0,
            "Fracturing Orb": 150.0,
            "Auric Gold": 55.0,
            "Bloodvial of Rithva": 50.0,
            "Sanguar Oil": 15.0,
            "Flesh Catalyst": 5.0,
            "Necrotic Catalyst": 8.0,
            "Refined Flesh Catalyst": 12.0,
            "Refined Necrotic Catalyst": 18.0,
        }
        cr = Crafter({}, bm_pool, None, prices, rng=random.Random(7))
        for base in ("Solar Amulet", "Heavy Belt"):
            it64 = Item(base, 64, bm_pool)
            it64.rarity = "rare"
            it64.mods.append(Mod("fire_res", "suffix", 1, 50, 35, "Fire"))
            self.assertFalse(cr.op_bloodvial(it64, {"name": "Bloodvial of Sevira"}), base)
            self.assertEqual(it64.cost, 0.0)

            it65 = Item(base, 65, bm_pool)
            it65.rarity = "rare"
            it65.mods.append(Mod("fire_res", "suffix", 1, 50, 35, "Fire"))
            self.assertTrue(cr.op_bloodvial(it65, {"name": "Bloodvial of Sevira"}), base)
            self.assertEqual(it65.mods[0].family, "bm_vamp")
            self.assertTrue(it65.mods[0].fractured)

        # 2. op_fracture strictly blocked on Jewels (even with 4 explicit mods!) and when
        #    unrevealed Forgemark/Bloodmark mods leave < 4 fracturable explicit mods
        for jewel_base in ("Ruby Jewel", "Sapphire Jewel", "Time-Lost Diamond"):
            it_j = Item(jewel_base, 82, bm_pool)
            it_j.rarity = "rare"
            it_j.mods = [
                Mod("life", "prefix", 1, 50, 90, "Life"),
                Mod("mana", "prefix", 1, 50, 70, "Mana"),
                Mod("fire_res", "suffix", 1, 50, 35, "Fire"),
                Mod("cold_res", "suffix", 1, 50, 35, "Cold"),
            ]
            self.assertFalse(cr.op_fracture(it_j, {}), jewel_base)
            self.assertEqual(it_j.cost, 0.0)
            self.assertFalse(it_j.has_fractured())

        # 4-mod item with 3 revealed explicit mods + 1 unrevealed Forgemark/Bloodmark/Sanguar Upgrade
        # -> only 3 fracturable mods -> Fracturing Orb is BLOCKED (0 cost, unfractured).
        for veil_fam in ("__forgemark__", "__bloodmark__", "__sanguar_upgrade__"):
            it_v = Item("Gold Ring", 82, self.pool)
            it_v.rarity = "rare"
            it_v.mods = [
                Mod("life", "prefix", 1, 54, 120, "Life"),
                Mod("mana", "prefix", 1, 75, 110, "Mana"),
                Mod("fire_res", "suffix", 1, 82, 42, "Fire"),
                Mod(veil_fam, "suffix", 0, 35, 0, "Unrevealed Veil", unrevealed=True),
            ]
            self.assertTrue(it_v.has_fm_veiled())
            self.assertFalse(cr.op_fracture(it_v, {}), veil_fam)
            self.assertEqual(it_v.cost, 0.0)
            self.assertFalse(it_v.has_fractured())

        # 3. op_catalyst strict slot separation: Refined = Jewels ONLY; standard = Rings & Amulets ONLY
        for jewel_base in ("Ruby Jewel", "Sapphire Jewel", "Time-Lost Diamond"):
            it_j = Item(jewel_base, 82, self.pool)
            it_j.rarity = "rare"
            # Standard Catalyst rejected on Jewel (0 cost, 0 quality)
            self.assertFalse(cr.op_catalyst(it_j, {"name": "Flesh Catalyst"}), jewel_base)
            self.assertEqual((it_j.quality, it_j.quality_tag, it_j.cost), (0.0, None, 0.0))
            # Refined Catalyst accepted on Jewel
            self.assertTrue(cr.op_catalyst(it_j, {"name": "Refined Necrotic Catalyst", "per_use": 5}), jewel_base)
            self.assertEqual(it_j.quality, 20.0)
            self.assertEqual(it_j.quality_tag, "minion")
            self.assertAlmostEqual(it_j.cost, 4 * 18.0, places=6)

        for jewell_base in ("Gold Ring", "Solar Amulet"):
            it_ra = Item(jewell_base, 82, self.pool)
            it_ra.rarity = "rare"
            # Refined Catalyst rejected on Rings & Amulets
            self.assertFalse(cr.op_catalyst(it_ra, {"name": "Refined Flesh Catalyst"}), jewell_base)
            self.assertEqual((it_ra.quality, it_ra.quality_tag, it_ra.cost), (0.0, None, 0.0))
            # Standard Catalyst accepted on Rings & Amulets
            self.assertTrue(cr.op_catalyst(it_ra, {"name": "Necrotic Catalyst", "per_use": 5}), jewell_base)
            self.assertEqual(it_ra.quality, 20.0)
            self.assertEqual(it_ra.quality_tag, "minion")

        for non_cat_base in ("Heavy Belt", "Bound Sandals", "Ancestral Tiara", "Omen Sceptre", "Tasalian Focus"):
            it_no = Item(non_cat_base, 82, self.pool)
            it_no.rarity = "rare"
            self.assertFalse(cr.op_catalyst(it_no, {"name": "Flesh Catalyst"}), non_cat_base)
            self.assertFalse(cr.op_catalyst(it_no, {"name": "Refined Flesh Catalyst"}), non_cat_base)
            self.assertEqual((it_no.quality, it_no.quality_tag, it_no.cost), (0.0, None, 0.0))

    def test_patch_1_0_1_full_side_necromancy_in_next_action_and_mdp(self):
        """1.0.1: Full-3/3-side Sinistral/Dextral Necromancy is emitted in compare_next_actions and solve_mdp
        (even when opposite side < 3), respects fractured mods, and matches Monte Carlo."""
        from poe2_craftsim.exact import solve_mdp
        from poe2_craftsim.mdp import _CraftProblem, _Recovery

        prices = {
            "Exalted Orb": 1.0,
            "Greater Exalted Orb": 4.0,
            "Perfect Exalted Orb": 40.0,
            "Omen of Sinistral Exaltation": 5.0,
            "Omen of Dextral Exaltation": 5.0,
            "Preserved Collarbone": 30.0,
            "Ancient Collarbone": 250.0,
            "Omen of Sinistral Necromancy": 3.0,
            "Omen of Dextral Necromancy": 3.0,
            "Omen of Abyssal Echoes": 25.0,
            "Omen of Light": 120.0,
            "Orb of Annulment": 15.0,
            "Divine Orb": 120.0,
        }

        # 1. next_action.py: 3P/0S and 3P/2S emit Sinistral Necromancy on full prefix side, matching MC!
        it_3p2s = Item("Gold Ring", 82, self.pool)
        it_3p2s.rarity = "rare"
        it_3p2s.mods = [
            Mod("life", "prefix", 3, 45, 80, "Life"),
            Mod("mana", "prefix", 3, 45, 70, "Mana"),
            Mod("evasion", "prefix", 3, 45, 90, "Evasion"),
            Mod("fire_res", "suffix", 1, 82, 42, "Fire"),
            Mod("cold_res", "suffix", 1, 82, 42, "Cold"),
        ]
        rows = compare_next_actions(it_3p2s, ["phys_att"], 2, prices, side="prefix")
        sin_row = next((r for r in rows if r["action"] == "Preserved Collarbone (prefix) + Sinistral Necro"), None)
        self.assertIsNotNone(sin_row)
        self.assertAlmostEqual(sin_row["cost_ex"], 30.0 + 3.0, places=6)

        # Verify Monte Carlo parity against Crafter.op_desecrate on the exact same 3P/2S item
        cr = Crafter({}, self.pool, None, prices, rng=random.Random(314))
        trials = 2500
        hits = 0
        for _ in range(trials):
            tmp = it_3p2s.clone()
            self.assertTrue(cr.op_desecrate(tmp, {
                "bone": "Preserved Collarbone",
                "omen": "Omen of Sinistral Necromancy",
                "prefer": [{"family": "phys_att", "max_tier": 2}],
            }))
            hits += any(m.family == "phys_att" and m.tier <= 2 for m in tmp.mods)
        self.assertAlmostEqual(hits / trials, sin_row["prob"], delta=0.03)

        # 2. next_action.py: Fractured mods are NEVER removed (all 3 fractured -> no bone rows; 2 fractured -> exact 1-branch Well)
        it_all_frac = it_3p2s.clone()
        for m in it_all_frac.side("prefix"):
            m.fractured = True
        self.assertEqual(compare_next_actions(it_all_frac, ["phys_att"], 2, prices, side="prefix"), [])

        it_2frac = it_3p2s.clone()
        it_2frac.mods[0].fractured = True  # life fractured
        it_2frac.mods[1].fractured = True  # mana fractured
        # Only evasion (unfractured) can be removed -> targeting evasion T1 works ONLY because evasion is unblocked!
        rows_2f = compare_next_actions(it_2frac, ["evasion"], 1, prices, side="prefix")
        self.assertTrue(any(r["action"] == "Preserved Collarbone (prefix) + Sinistral Necro" for r in rows_2f))
        # Targeting life T1 returns [] because life is fractured and can never be removed!
        self.assertEqual(compare_next_actions(it_2frac, ["life"], 1, prices, side="prefix"), [])

        # 3. mdp.py: _desecrate_actions emits full-3/3-side Sinistral Necromancy (with exact prob sum=1.0),
        #    blocks it when all side mods are fractured, and solve_mdp solves a full-3P/0S craft cleanly!
        spec = {
            "name": "Full 3P Sinistral Necro MDP",
            "base": "Gold Ring",
            "ilvl": 82,
            "base_cost": 5000.0,
            "start_rarity": "rare",
            "start_hits": [],
            "start_junk_p": 3,
            "start_junk_s": 0,
            "start_desec": 0,
            "targets": [
                {"label": "Flat Phys", "side": "prefix", "families": ["phys_att"], "max_tier": 2},
            ],
            "allow_catalysts": False,
            "allow_desecrate": True,
            "allow_annul": False,
            "allow_omen_of_light": True,
        }
        rec = _Recovery.from_spec(spec, False, 0.0, None, False)
        prob = _CraftProblem(spec, self.pool, prices, rec)
        full_state = (2, 0, 3, 0, 0)
        rep_full = Item("Gold Ring", 82, self.pool)
        rep_full.rarity = "rare"
        rep_full.mods = [
            Mod("life", "prefix", 3, 45, 80, "Life"),
            Mod("mana", "prefix", 3, 45, 70, "Mana"),
            Mod("evasion", "prefix", 3, 45, 90, "Evasion"),
        ]
        desec_acts = prob._desecrate_actions(rep_full, full_state)
        self.assertTrue(any(name == "Collarbone (prefix) + Sinistral Necro" for name, _, _ in desec_acts))
        for _name, _cost, trans in desec_acts:
            self.assertAlmostEqual(sum(p for _, p in trans), 1.0, places=10)

        # If all 3 prefixes on rep are fractured -> 0 full-side desecrate actions emitted
        rep_frac = rep_full.clone()
        for m in rep_frac.mods:
            m.fractured = True
        self.assertEqual(prob._desecrate_actions(rep_frac, full_state), [])

        # End-to-end solve_mdp reaches goal from 3P/0S using Sinistral Necro (no annul allowed; previously INF!)
        spec["base_cost"] = 50000.0
        spec["targets"] = [
            {"label": "Flat Attack", "side": "prefix", "families": ["phys_att", "fire_att", "cold_att", "ltng_att"], "max_tier": 3},
        ]
        solved = solve_mdp(spec, self.pool, prices, mc_rollouts=3000, seed=19)
        self.assertLess(solved["expected_cost_ex"], 50000.0 + 3000.0)
        self.assertTrue(any("Sinistral Necro" in row["action"] for row in solved["policy"]))
        self.assertAlmostEqual(solved["mc_mean_ex"], solved["expected_cost_ex"], delta=150.0)

    def test_patch_1_0_1_desecrate_echoes_cap_unrevealed_lord_omen_and_light_retry_necro_charge(self):
        """1.0.1 op_desecrate parity: echoes capped <= 1; unrevealed_only pays & stores pool_omen for reveal;
        light_retries does NOT charge Sinistral/Dextral Necromancy on retries when opposite side is already full (3/3)."""
        prices = {
            "Preserved Collarbone": 30.0,
            "Omen of Sinistral Necromancy": 10.0,
            "Omen of Dextral Necromancy": 10.0,
            "Omen of the Sovereign": 40.0,
            "Omen of Abyssal Echoes": 100.0,
            "Omen of Light": 200.0,
            "Orb of Annulment": 20.0,
        }

        # 1. echoes capped to <= 1: passing echoes=4 charges Echoes ONLY ONCE and rerolls at most once!
        it_e = Item("Gold Ring", 82, self.pool)
        it_e.rarity = "rare"
        cr_e = Crafter({}, self.pool, None, prices, rng=random.Random(1))
        self.assertTrue(cr_e.op_desecrate(it_e, {
            "bone": "Preserved Collarbone",
            "side": "suffix",
            "prefer": ["not_a_real_family"],
            "echoes": 4,
        }))
        # Bone (30) + 1x Echoes (100) = 130 (NOT 30 + 4*100 = 430!)
        self.assertAlmostEqual(it_e.cost, 130.0, places=6)

        # Verify probability with echoes=5 matches echoes=1 (1 - 0.25^2 = 0.9375, NOT 1 - 0.25^6 = 0.9998)
        u_hits = 0
        trials = 1500
        cr_u = Crafter({}, self.pool, None, prices, rng=random.Random(55))
        for _ in range(trials):
            tmp = Item("Gold Ring", 82, self.pool)
            tmp.rarity = "rare"
            self.assertTrue(cr_u.op_desecrate(tmp, {
                "bone": "Preserved Collarbone",
                "side": "suffix",
                "pool_omen": "Omen of the Sovereign",
                "prefer": ["hyb_ltng_chaos"],
                "echoes": 5,
            }))
            u_hits += tmp.mods[0].family == "hyb_ltng_chaos"
            self.assertAlmostEqual(tmp.cost, 30.0 + 40.0 + 100.0, places=6)
        self.assertAlmostEqual(u_hits / trials, 1.0 - 0.25 ** 2, delta=0.025)

        # 2. unrevealed_only=True pays & persists pool_omen on the pending veil, and op_reveal_desecrate uses it!
        for seed in range(15):
            cr_ur = Crafter({}, self.pool, None, prices, rng=random.Random(seed))
            it_ur = Item("Gold Ring", 82, self.pool)
            it_ur.rarity = "rare"
            self.assertTrue(cr_ur.op_desecrate(it_ur, {
                "bone": "Preserved Collarbone",
                "side": "prefix",
                "omen": "Omen of Sinistral Necromancy",
                "pool_omen": "Omen of the Liege",
                "unrevealed_only": True,
            }))
            # Paid bone (30) + Sinistral Necro (10) + Liege (40 fallback -> check via explicit price)
            self.assertTrue(any(m.family == "__unrevealed__" and "lord:amanamu" in m.tags for m in it_ur.mods))
            cost_after_bone = it_ur.cost
            # Amanamu has exactly 3 ring prefixes -> op_reveal_desecrate with NO pool argument hits preferred Amanamu mod 100%!
            amanamu_pref = self.pool.desecrated["amanamu"]["prefix"][0][0]
            self.assertTrue(cr_ur.op_reveal_desecrate(it_ur, {"prefer": [amanamu_pref]}))
            self.assertEqual([m.family for m in it_ur.mods], [amanamu_pref])
            self.assertTrue(it_ur.mods[0].desecrated and not it_ur.mods[0].unrevealed)
            # No double-charge for bone/omen/pool_omen on reveal (0 echoes)
            self.assertAlmostEqual(it_ur.cost, cost_after_bone, places=6)

        # Verify exact pool_omen cost paid on unrevealed_only=True
        it_pc = Item("Gold Ring", 82, self.pool)
        it_pc.rarity = "rare"
        cr_pc = Crafter({}, self.pool, None, prices, rng=random.Random(2))
        self.assertTrue(cr_pc.op_desecrate(it_pc, {
            "bone": "Preserved Collarbone",
            "side": "suffix",
            "omen": "Omen of Dextral Necromancy",
            "pool_omen": "Omen of the Sovereign",
            "unrevealed_only": True,
        }))
        self.assertAlmostEqual(it_pc.cost, 30.0 + 10.0 + 40.0, places=6)

        # 3. light_retries > 0: on 3P/3S (opposite side full 3/3), Sinistral Necromancy is charged ONLY on attempt 0, NOT on retries!
        it_3p3s = Item("Gold Ring", 82, self.pool)
        it_3p3s.rarity = "rare"
        it_3p3s.mods = [
            Mod("life", "prefix", 3, 45, 80, "Life"),
            Mod("mana", "prefix", 3, 45, 70, "Mana"),
            Mod("evasion", "prefix", 3, 45, 90, "Evasion"),
            Mod("fire_res", "suffix", 1, 82, 42, "Fire"),
            Mod("cold_res", "suffix", 1, 82, 42, "Cold"),
            Mod("ltng_res", "suffix", 1, 82, 42, "Ltng"),
        ]
        cr_lr = Crafter({}, self.pool, None, prices, rng=random.Random(3))
        self.assertTrue(cr_lr.op_desecrate(it_3p3s, {
            "bone": "Preserved Collarbone",
            "omen": "Omen of Sinistral Necromancy",
            "prefer": ["not_a_real_family"],
            "light_retries": 3,
        }))
        # 4 bones (4*30=120) + 1x Sinistral Necro (10, attempt 0 only!) + 3x (Light 200 + Annul 20 = 660) = 790
        self.assertAlmostEqual(it_3p3s.cost, 4 * 30.0 + 1 * 10.0 + 3 * (200.0 + 20.0), places=6)

        # Contrast: on 3P/2S (opposite side STILL open 2/3), Sinistral Necromancy IS charged on all 4 attempts!
        it_3p2s = Item("Gold Ring", 82, self.pool)
        it_3p2s.rarity = "rare"
        it_3p2s.mods = [
            Mod("life", "prefix", 3, 45, 80, "Life"),
            Mod("mana", "prefix", 3, 45, 70, "Mana"),
            Mod("evasion", "prefix", 3, 45, 90, "Evasion"),
            Mod("fire_res", "suffix", 1, 82, 42, "Fire"),
            Mod("cold_res", "suffix", 1, 82, 42, "Cold"),
        ]
        self.assertTrue(cr_lr.op_desecrate(it_3p2s, {
            "bone": "Preserved Collarbone",
            "omen": "Omen of Sinistral Necromancy",
            "prefer": ["not_a_real_family"],
            "light_retries": 3,
        }))
        # 4 bones (120) + 4x Sinistral Necro (40) + 3x (Light 200 + Annul 20 = 660) = 820
        self.assertAlmostEqual(it_3p2s.cost, 4 * (30.0 + 10.0) + 3 * (200.0 + 20.0), places=6)

    def test_patch_1_0_1_fracture_with_unrevealed_forgemarks(self):
        """1.0.1: Unrevealed Forgemarks/Bloodmarks do NOT count toward Fracturing Orb's >=4 fracturable-mod gate.
        - 6-mod Rare with 2 unrevealed Hides -> 4 fracturable mods -> legal 1/4 across ONLY the 4 revealed mods;
          subsequent Reforging Bench reveal still locks both Hides -> 3 simultaneous Fractured mods!
        - 4-mod Rare with 1 unrevealed Hide -> 3 fracturable mods -> BLOCKED (0 cost).
        """
        boots_pool = Pool({
            "prefixes": [
                {"family": f"p{i}", "group": f"P{i}", "text": f"P{i} #", "tags": [], "tiers": [[1, 60, 10, 20, 1000]]}
                for i in range(6)
            ],
            "suffixes": [
                {"family": f"s{i}", "group": f"S{i}", "text": f"S{i} #", "tags": [], "tiers": [[1, 60, 10, 20, 1000]]}
                for i in range(6)
            ],
        })
        prices = {
            "Incurable Hide": 55.0,
            "Auric Gold": 55.0,
            "Bloodvial of Rithva": 50.0,
            "Fracturing Orb": 150.0,
        }

        # 1. Blocked: 4-mod Rare with 1 unrevealed Hide (3 revealed + 1 veiled = 3 fracturable < 4)
        cr_blk = Crafter({}, boots_pool, None, prices, rng=random.Random(11))
        it_4m = Item("Bound Sandals", 82, boots_pool)
        it_4m.rarity = "rare"
        it_4m.mods = [
            Mod("p0", "prefix", 1, 60, 15, "P0"),
            Mod("p1", "prefix", 1, 60, 15, "P1"),
            Mod("s0", "suffix", 1, 60, 15, "S0"),
            Mod("s1", "suffix", 1, 60, 15, "S1"),
        ]
        self.assertTrue(cr_blk.op_forgemark(it_4m, {"name": "Incurable Hide", "target_family": "s1", "unrevealed_only": True}))
        cost_before = it_4m.cost
        self.assertFalse(cr_blk.op_fracture(it_4m, {}))
        self.assertAlmostEqual(it_4m.cost, cost_before, places=6)
        self.assertFalse(it_4m.has_fractured())

        # Also blocked: 5-mod Rare with 2 unrevealed Hides (3 revealed + 2 veiled = 3 fracturable < 4)
        it_5m_2h = it_4m.clone()
        it_5m_2h.mods.append(Mod("s2", "suffix", 1, 60, 15, "S2"))
        self.assertTrue(cr_blk.op_forgemark(it_5m_2h, {"name": "Incurable Hide", "target_family": "s2", "unrevealed_only": True}))
        self.assertFalse(cr_blk.op_fracture(it_5m_2h, {}))
        self.assertFalse(it_5m_2h.has_fractured())

        # 2. Legal: 6-mod Rare with 2 unrevealed Hides -> 4 fracturable mods -> exact 1/4 uniform odds
        #    across ONLY the 4 revealed explicit mods, NEVER hitting either unrevealed Hide;
        #    subsequent Reforging Bench reveal locks both Hides -> 3 simultaneous Fractured mods!
        base_6m = Item("Bound Sandals", 82, boots_pool)
        base_6m.rarity = "rare"
        base_6m.mods = [
            Mod("p0", "prefix", 1, 60, 15, "P0"),
            Mod("p1", "prefix", 1, 60, 15, "P1"),
            Mod("p2", "prefix", 1, 60, 15, "P2"),
            Mod("s0", "suffix", 1, 60, 15, "S0"),
            Mod("s1", "suffix", 1, 60, 15, "S1"),
            Mod("s2", "suffix", 1, 60, 15, "S2"),
        ]
        cr_setup = Crafter({}, boots_pool, None, prices, rng=random.Random(12))
        self.assertTrue(cr_setup.op_forgemark(base_6m, {"name": "Incurable Hide", "target_family": "p2", "unrevealed_only": True}))
        self.assertTrue(cr_setup.op_forgemark(base_6m, {"name": "Incurable Hide", "target_family": "s2", "unrevealed_only": True}))
        self.assertEqual(len(base_6m.mods), 6)
        self.assertEqual(len([m for m in base_6m.mods if m.unrevealed]), 2)

        revealed_fams = ("p0", "p1", "s0", "s1")
        hit_counts = dict.fromkeys(revealed_fams, 0)
        trials = 2000
        cr_mc = Crafter({}, boots_pool, None, prices, rng=random.Random(2026))
        for _ in range(trials):
            it_try = base_6m.clone()
            self.assertTrue(cr_mc.op_fracture(it_try, {}))
            frac = [m for m in it_try.mods if m.fractured]
            self.assertEqual(len(frac), 1)
            self.assertFalse(frac[0].unrevealed)
            self.assertIn(frac[0].family, hit_counts)
            hit_counts[frac[0].family] += 1
        for fam, cnt in hit_counts.items():
            self.assertAlmostEqual(cnt / trials, 0.25, delta=0.03, msg=f"uniform 1/4 for {fam}")

        # Full workflow: Fracturing Orb -> Reforging Bench reveal yields 3 simultaneous Fractured mods
        it_full = base_6m.clone()
        cr_full = Crafter({}, boots_pool, None, prices, rng=random.Random(77))
        self.assertTrue(cr_full.op_fracture(it_full, {}))
        self.assertEqual(len([m for m in it_full.mods if m.fractured]), 1)
        # Item is now fractured -> cannot stack more Forgemarks or Fracture again
        self.assertFalse(cr_full.op_forgemark(it_full, {"name": "Incurable Hide"}))
        self.assertFalse(cr_full.op_fracture(it_full, {}))
        # Pending unrevealed Hides STILL reveal and fracture at the Reforging Bench -> 3 Fractured mods!
        self.assertTrue(cr_full.op_reveal_forgemark(it_full, {}))
        self.assertFalse(it_full.has_fm_veiled())
        self.assertEqual(len(it_full.mods), 6)
        self.assertEqual(len([m for m in it_full.mods if m.fractured]), 3)
        self.assertEqual(len({m.family for m in it_full.mods}), 6)

        # 3. Legal: 5-mod Rare with 4 revealed explicit mods + 1 unrevealed Bloodmark -> Fracture + Reveal = 2 Fractured mods
        it_bm = Item("Gold Ring", 82, self.pool)
        it_bm.rarity = "rare"
        it_bm.mods = [
            Mod("life", "prefix", 1, 54, 120, "Life"),
            Mod("mana", "prefix", 1, 75, 110, "Mana"),
            Mod("fire_res", "suffix", 1, 82, 42, "Fire"),
            Mod("cold_res", "suffix", 1, 82, 42, "Cold"),
            Mod("ltng_res", "suffix", 1, 82, 42, "Ltng"),
        ]
        cr_ring = Crafter({}, self.pool, None, prices, rng=random.Random(88))
        self.assertTrue(cr_ring.op_bloodvial(it_bm, {"name": "Bloodvial of Rithva", "target_family": "ltng_res", "unrevealed_only": True}))
        self.assertTrue(cr_ring.op_fracture(it_bm, {}))
        self.assertTrue(cr_ring.op_reveal_forgemark(it_bm, {}))
        self.assertEqual(len([m for m in it_bm.mods if m.fractured]), 2)
        self.assertTrue(any("bloodmark" in m.tags and m.fractured for m in it_bm.mods))

    def test_patch_1_0_1_magic_orb_of_alchemy_parity(self):
        """1.0.1: Orb of Alchemy upgrades Normal OR Magic items (1-mod or 2-mod, unfractured or fractured) to a 4-mod Rare."""
        prices = {
            "Orb of Alchemy": 8.0,
            "Omen of Sinistral Alchemy": 5.0,
            "Omen of Dextral Alchemy": 5.0,
        }
        cr = Crafter({}, self.pool, None, prices, rng=random.Random(31))

        # 1. Plain unfractured 1-mod and 2-mod Magic items -> 4-mod Rare
        for mods in (
            [Mod("life", "prefix", 3, 38, 80, "Life")],
            [Mod("life", "prefix", 3, 38, 80, "Life"), Mod("fire_res", "suffix", 3, 50, 32, "Fire")],
        ):
            it = Item("Gold Ring", 82, self.pool)
            it.rarity = "magic"
            it.mods = list(mods)
            self.assertTrue(cr.op_alchemy(it, {}))
            self.assertEqual(it.rarity, "rare")
            self.assertEqual(it.nmods(), 4)
            self.assertAlmostEqual(it.cost, 8.0, places=6)

        # 2. Magic + Dextral Alchemy -> 1P / 3S 4-mod Rare
        it_dex = Item("Gold Ring", 82, self.pool)
        it_dex.rarity = "magic"
        it_dex.mods = [Mod("life", "prefix", 3, 38, 80, "Life")]
        self.assertTrue(cr.op_alchemy(it_dex, {"side": "suffix"}))
        self.assertEqual(it_dex.rarity, "rare")
        self.assertEqual(len(it_dex.side("prefix")), 1)
        self.assertEqual(len(it_dex.side("suffix")), 3)
        self.assertAlmostEqual(it_dex.cost, 13.0, places=6)

        # 3. Rare item -> blocked (0 cost)
        it_rare = Item("Gold Ring", 82, self.pool)
        it_rare.rarity = "rare"
        it_rare.mods = [Mod("life", "prefix", 1, 54, 120, "Life")]
        self.assertFalse(cr.op_alchemy(it_rare, {}))
        self.assertEqual(it_rare.cost, 0.0)

    def test_patch_1_0_1_max_one_bloodmark_and_forgemark_stacking(self):
        """k57: Max 1 Bloodmark per item (blocks 2nd Bloodvial on pending OR revealed Bloodmark across
        Eldra/Rithva/Sevira/Komaki/Bloodstone), while Forgemark + Bloodvial stack in either order before single Reveal."""
        am_pool = Pool({
            "prefixes": [
                {"family": "life", "group": "IncreasedLife", "text": "+# to maximum Life", "tags": ["life"], "tiers": [[1, 70, 80, 99, 1000]]},
                {"family": "mana", "group": "IncreasedMana", "text": "+# to maximum Mana", "tags": ["mana"], "tiers": [[1, 70, 80, 99, 1000]]},
                {"family": "spirit", "group": "BaseSpirit", "text": "+# to Spirit", "tags": [], "tiers": [[1, 54, 47, 50, 1000]]},
            ],
            "suffixes": [
                {"family": "fire_res", "group": "FireResistance", "text": "+#% Fire", "tags": ["fire"], "tiers": [[1, 70, 36, 40, 1000]]},
                {"family": "cold_res", "group": "ColdResistance", "text": "+#% Cold", "tags": ["cold"], "tiers": [[1, 70, 36, 40, 1000]]},
                {"family": "ltng_res", "group": "LightningResistance", "text": "+#% Ltng", "tags": ["lightning"], "tiers": [[1, 70, 36, 40, 1000]]},
            ],
            "bloodmarks": [
                {"side": "suffix", "ilvl": 65, "weight": 1, "family": "bm_rithva", "text": "Rithva Mod #", "lo": 5, "hi": 10, "tags": ["conquerors_maraketh_mod"]},
                {"side": "suffix", "ilvl": 65, "weight": 1, "family": "bm_sevira", "text": "Sevira Mod #", "lo": 1, "hi": 1, "tags": ["conquerors_vampire_mod"]},
                {"side": "suffix", "ilvl": 65, "weight": 1, "family": "bm_eldra", "text": "Eldra Mod #", "lo": 5, "hi": 10, "tags": ["conquerors_ezomyte_mod"]},
                {"side": "suffix", "ilvl": 65, "weight": 1, "family": "bm_komaki", "text": "Komaki Mod #", "lo": 20, "hi": 30, "tags": ["conquerors_karui_mod"]},
            ],
        })
        prices = {
            "Auric Gold": 55.0,
            "Incurable Hide": 55.0,
            "Sanguine Iron": 55.0,
            "Bloodvial of Rithva": 50.0,
            "Bloodvial of Sevira": 60.0,
            "Bloodvial of Eldra": 40.0,
            "Bloodvial of Komaki": 35.0,
        }
        cr = Crafter({}, am_pool, None, prices, rng=random.Random(57))

        # 1. Pending unrevealed Bloodmark blocks a 2nd Bloodvial (same OR cross-faction Rithva -> Sevira),
        #    while allowing Forgemark stacking in BOTH orders before single Reveal.
        for base, fm_name, bv1, bv2 in (
            ("Solar Amulet", "Auric Gold", "Bloodvial of Rithva", "Bloodvial of Sevira"),
            ("Solar Amulet", "Auric Gold", "Bloodvial of Sevira", "Bloodvial of Rithva"),
            ("Tasalian Focus", "Incurable Hide", "Bloodvial of Eldra", "Bloodvial of Eldra"),
            ("Omen Sceptre", "Sanguine Iron", "Bloodvial of Komaki", "Bloodvial of Komaki"),
        ):
            # Order A: Bloodvial first -> 2nd Bloodvial blocked -> Forgemark allowed -> single Reveal fractures both
            it_a = Item(base, 82, am_pool)
            it_a.rarity = "rare"
            it_a.mods = [
                Mod("life", "prefix", 1, 70, 90, "Life"),
                Mod("fire_res", "suffix", 1, 70, 38, "Fire"),
                Mod("cold_res", "suffix", 1, 70, 38, "Cold"),
            ]
            self.assertTrue(cr.op_bloodvial(it_a, {"name": bv1, "target_family": "cold_res", "unrevealed_only": True}), base)
            self.assertTrue(it_a.has_bloodmark(), base)
            self.assertFalse(it_a.has_fractured(), base)
            # Unrevealed Bloodmark must NOT falsely flag features()["desecrated"] == 1
            self.assertEqual(it_a.features()["desecrated"], 0, base)
            cost_after_bv1 = it_a.cost
            self.assertFalse(cr.op_bloodvial(it_a, {"name": bv2, "target_family": "fire_res", "unrevealed_only": True}), (base, bv2))
            self.assertAlmostEqual(it_a.cost, cost_after_bv1, places=6)
            self.assertTrue(cr.op_forgemark(it_a, {"name": fm_name, "target_family": "life", "unrevealed_only": True}), base)
            self.assertEqual(it_a.features()["desecrated"], 0, base)
            self.assertTrue(cr.op_reveal_forgemark(it_a, {}), base)
            self.assertEqual(len([m for m in it_a.mods if m.fractured]), 2, base)
            self.assertTrue(it_a.has_bloodmark(), base)

            # Order B: Forgemark first -> Bloodvial allowed -> 2nd Bloodvial blocked -> single Reveal fractures both
            it_b = Item(base, 82, am_pool)
            it_b.rarity = "rare"
            it_b.mods = [
                Mod("life", "prefix", 1, 70, 90, "Life"),
                Mod("fire_res", "suffix", 1, 70, 38, "Fire"),
                Mod("cold_res", "suffix", 1, 70, 38, "Cold"),
            ]
            self.assertTrue(cr.op_forgemark(it_b, {"name": fm_name, "target_family": "life", "unrevealed_only": True}), base)
            self.assertFalse(it_b.has_bloodmark(), base)
            self.assertTrue(cr.op_bloodvial(it_b, {"name": bv1, "target_family": "cold_res", "unrevealed_only": True}), base)
            self.assertTrue(it_b.has_bloodmark(), base)
            self.assertFalse(cr.op_bloodvial(it_b, {"name": bv2, "target_family": "fire_res", "unrevealed_only": True}), (base, bv2))
            self.assertTrue(cr.op_reveal_forgemark(it_b, {}), base)
            self.assertEqual(len([m for m in it_b.mods if m.fractured]), 2, base)

        # 2. Revealed Bloodmark (even if fractured=False, e.g. parsed from clipboard without (fractured) tag or tagged conquerors_*)
        #    MUST block a 2nd Bloodvial with 0 cost charged!
        parsed_bm = parse_item_text(
            "Rarity: Rare\nStorm Band\nGold Ring\n--------\nItem Level: 82\n--------\n"
            "Break 15% of Armour on Heavy Stunning an Enemy\n+42% to Fire Resistance\n",
            self.pool,
        )
        self.assertFalse(parsed_bm.has_fractured())
        self.assertTrue(parsed_bm.has_bloodmark())
        cr_ring = Crafter({}, self.pool, None, prices, rng=random.Random(58))
        self.assertFalse(cr_ring.op_bloodvial(parsed_bm, {"name": "Bloodvial of Rithva", "target_family": "fire_res"}))
        self.assertEqual(parsed_bm.cost, 0.0)

        for revealed_mod in (
            Mod("bm_eldra", "suffix", 1, 65, 8, "Eldra Mod", ["conquerors_ezomyte_mod"], fractured=False),
            Mod("bm_eldra", "suffix", 1, 65, 8, "Eldra Mod", [], fractured=False),
        ):
            it_rev = Item("Tasalian Focus", 82, am_pool)
            it_rev.rarity = "rare"
            it_rev.mods = [revealed_mod, Mod("fire_res", "suffix", 1, 70, 38, "Fire")]
            self.assertTrue(it_rev.has_bloodmark())
            self.assertFalse(cr.op_bloodvial(it_rev, {"name": "Bloodvial of Eldra", "target_family": "fire_res"}))
            self.assertEqual(it_rev.cost, 0.0)

    def test_patch_1_0_1_pre_breach_unrevealed_forgemark_bloodmark_and_full_prefix_safety(self):
        """k59: Essence of the Breach is legal on unfractured items carrying unrevealed Forgemarks/Bloodmarks
        (only blocked once actually Fractured after Reveal); with 3/3 Prefixes full and NO Omen, it removes
        1 unfractured Prefix (0% risk to Suffix Bloodmarks/Forgemarks, 0 Crystallisation Omen cost)."""
        prices = {
            "Auric Gold": 55.0,
            "Bloodvial of Rithva": 50.0,
            "Essence of the Breach": 120.0,
            "Omen of Sinistral Crystallisation": 200.0,
            "Fracturing Orb": 150.0,
        }

        # 1. Across 50 seeds: 3/3 Prefixes + unrevealed Suffix Bloodmark + unrevealed Suffix Forgemark
        #    -> un-omened Essence of the Breach removes ONLY a Prefix (0% risk to Suffix Bloodmark/Forgemark),
        #       charges ONLY Essence of the Breach (no Sinistral Crystallisation), unlocks 40% max quality,
        #       blocks further Forgemarks/Bloodvials/Fracture, and pending marks still reveal cleanly!
        for seed in range(50):
            cr = Crafter({}, self.pool, None, prices, rng=random.Random(seed))
            it = Item("Gold Ring", 82, self.pool)
            it.rarity = "rare"
            it.mods = [
                Mod("life", "prefix", 1, 54, 120, "+# to maximum Life"),
                Mod("mana", "prefix", 1, 75, 165, "+# to maximum Mana"),
                Mod("evasion", "prefix", 1, 70, 210, "+# to Evasion Rating"),
                Mod("fire_res", "suffix", 1, 82, 42, "+#% Fire"),
                Mod("cold_res", "suffix", 1, 82, 42, "+#% Cold"),
                Mod("ltng_res", "suffix", 1, 82, 42, "+#% Ltng"),
            ]
            self.assertTrue(cr.op_bloodvial(it, {"name": "Bloodvial of Rithva", "target_family": "ltng_res", "unrevealed_only": True}))
            self.assertTrue(cr.op_forgemark(it, {"name": "Auric Gold", "target_family": "cold_res", "unrevealed_only": True}))
            self.assertFalse(it.has_fractured())
            cost_before_breach = it.cost

            # Apply Essence of the Breach WITHOUT any Crystallisation Omen
            self.assertTrue(cr.op_essence(it, {"name": "Essence of the Breach"}))
            # Charged ONLY Essence of the Breach (no Sinistral Crystallisation!)
            self.assertAlmostEqual(it.cost - cost_before_breach, 120.0, places=6)
            # 0% risk to Suffixes: fire_res + unrevealed Bloodmark + unrevealed Forgemark ALL survived!
            self.assertEqual(len(it.side("prefix")), 3)
            self.assertEqual(len(it.side("suffix")), 3)
            self.assertEqual({m.family for m in it.side("suffix")}, {"fire_res", "__bloodmark__", "__forgemark__"})
            self.assertIn("breach_max_quality", it.families())
            self.assertTrue(it.has_fractured())
            self.assertEqual(it.max_quality, 40)

            # Now fractured -> further Forgemark, Bloodvial, Fracture, or 2nd Breach blocked
            self.assertFalse(cr.op_forgemark(it, {"name": "Auric Gold"}))
            self.assertFalse(cr.op_bloodvial(it, {"name": "Bloodvial of Rithva"}))
            self.assertFalse(cr.op_fracture(it, {}))
            self.assertFalse(cr.op_essence(it, {"name": "Essence of the Breach"}))

            # Pending Suffix Bloodmark & Forgemark STILL reveal cleanly -> 3 Fractured mods!
            self.assertTrue(cr.op_reveal_forgemark(it, {}))
            self.assertFalse(it.has_fm_veiled())
            self.assertEqual(len([m for m in it.mods if m.fractured]), 3)
            self.assertTrue(any("bloodmark" in m.tags and m.fractured for m in it.mods))

        # 2. Contrast: AFTER Reveal (item is now Fractured), Essence of the Breach is strictly blocked (0 cost)
        cr_post = Crafter({}, self.pool, None, prices, rng=random.Random(7))
        it_post = Item("Gold Ring", 82, self.pool)
        it_post.rarity = "rare"
        it_post.mods = [
            Mod("life", "prefix", 1, 54, 120, "Life"),
            Mod("mana", "prefix", 1, 75, 165, "Mana"),
            Mod("evasion", "prefix", 1, 70, 210, "Evasion"),
            Mod("fire_res", "suffix", 1, 82, 42, "Fire"),
        ]
        self.assertTrue(cr_post.op_bloodvial(it_post, {"name": "Bloodvial of Rithva", "target_family": "fire_res"}))
        self.assertTrue(it_post.has_fractured())
        cost_before = it_post.cost
        self.assertFalse(cr_post.op_essence(it_post, {"name": "Essence of the Breach"}))
        self.assertAlmostEqual(it_post.cost, cost_before, places=6)

        # 3. With only 2/3 Prefixes + unrevealed Suffix Bloodmark, Sinistral Crystallisation (via `omen`) protects Suffix 100%
        for seed in range(20):
            cr_sin = Crafter({}, self.pool, None, prices, rng=random.Random(seed))
            it_2p = Item("Gold Ring", 82, self.pool)
            it_2p.rarity = "rare"
            it_2p.mods = [
                Mod("life", "prefix", 1, 54, 120, "Life"),
                Mod("mana", "prefix", 1, 75, 165, "Mana"),
                Mod("fire_res", "suffix", 1, 82, 42, "Fire"),
                Mod("cold_res", "suffix", 1, 82, 42, "Cold"),
            ]
            self.assertTrue(cr_sin.op_bloodvial(it_2p, {"name": "Bloodvial of Rithva", "target_family": "cold_res", "unrevealed_only": True}))
            cost_b = it_2p.cost
            self.assertTrue(cr_sin.op_essence(it_2p, {
                "name": "Essence of the Breach",
                "omen": "Omen of Sinistral Crystallisation",
            }))
            self.assertAlmostEqual(it_2p.cost - cost_b, 120.0 + 200.0, places=6)
            self.assertTrue(any(m.family == "__bloodmark__" for m in it_2p.side("suffix")))

        # 4. parse_item_text restores max_quality=40 & fractured=True on parsed Essence of the Breach items
        parsed_br = parse_item_text(
            "Rarity: Rare\nBreach Band\nGold Ring\n--------\nQuality (Caster Modifiers): +34%\n"
            "Item Level: 82\n--------\n+20% to Maximum Quality\n+42% to Fire Resistance\n",
            self.pool,
        )
        self.assertEqual(parsed_br.max_quality, 40)
        self.assertEqual(parsed_br.quality, 34)
        self.assertEqual(parsed_br.quality_tag, "caster")
        self.assertTrue(parsed_br.has_fractured())

    def test_patch_1_0_1_catalyst_breakpoints_q34_vs_q40_and_tag_matching(self):
        """Jewellery Catalyst integer-floor breakpoints (Q34% vs Q40% for +3->+4 taking 17 vs 20 catalysts at i82)
        and exact Sibilant (caster) vs Neural (mana) vs Necrotic (minion) tag matching on real Amulet mods."""
        import json
        from pathlib import Path

        from poe2_craftsim import (
            catalyst_expected_uses,
            catalyst_quality_breakpoint,
            catalyst_scaled,
            poe2db_slot_to_pool_dict,
        )
        from poe2_craftsim.exact import exact_add_distribution

        # 1. Exact integer-floor scaling & breakpoint math
        self.assertEqual(catalyst_quality_breakpoint(3, 4), 34)
        self.assertEqual(catalyst_scaled(3, 33, True), 3)
        self.assertEqual(catalyst_scaled(3, 34, True), 4)
        self.assertEqual(catalyst_scaled(3, 40, True), 4)
        self.assertEqual(catalyst_quality_breakpoint(2, 3), 50)
        self.assertEqual(catalyst_scaled(2, 49, True), 2)
        self.assertEqual(catalyst_scaled(2, 50, True), 3)
        self.assertEqual(catalyst_quality_breakpoint(4, 5), 25)
        self.assertEqual(catalyst_quality_breakpoint(5, 6), 20)
        self.assertEqual(catalyst_quality_breakpoint(1, 2), 100)
        self.assertEqual(catalyst_quality_breakpoint(3, 3), 0)
        with self.assertRaises(ValueError):
            catalyst_quality_breakpoint(0, 1)

        # At ilvl 82 (gain = 2% per catalyst): Q34% takes 17 catalysts vs 20 for Q40%!
        self.assertEqual(catalyst_expected_uses(82, 34), 17)
        self.assertEqual(catalyst_expected_uses(82, 40), 20)
        self.assertEqual(catalyst_expected_uses(82, 20), 10)

        # 2. Load real Amulet pool from tests/golden/crafting_golden_v1.json (reconciled Mods.datc64 tags)
        golden = json.loads((Path(__file__).parent / "golden" / "crafting_golden_v1.json").read_text(encoding="utf-8"))
        am_pool = Pool(poe2db_slot_to_pool_dict(golden["pools"]["Amulet"], "Amulet"))
        am_prices = {
            "Sibilant Catalyst": 15.0,
            "Neural Catalyst": 12.0,
            "Necrotic Catalyst": 18.0,
            "Carapace Catalyst": 10.0,
            "Exalted Orb": 1.0,
        }
        cr = Crafter({}, am_pool, None, am_prices, rng=random.Random(34))

        def make_breach_amulet():
            it = Item("Solar Amulet", 82, am_pool)
            it.rarity = "rare"
            it.mods = [
                Mod("breach_max_quality", "prefix", 0, 72, 20, "+#% to Maximum Quality", [], crafted=True, fractured=True, max_quality_bonus=20),
                Mod("mana", "prefix", 1, 82, 180, "+# to maximum Mana", am_pool.family_tags("mana")),
                Mod("spelldamage", "prefix", 1, 75, 45, "#% increased Spell Damage", am_pool.family_tags("spelldamage")),
                Mod("spirit", "prefix", 1, 54, 50, "+# to Spirit", am_pool.family_tags("spirit")),
                Mod("gem_level_spell", "suffix", 1, 75, 3, "+# to Level of all Spell Skills", am_pool.family_tags("gem_level_spell")),
                Mod("gem_level_minion", "suffix", 1, 75, 3, "+# to Level of all Minion Skills", am_pool.family_tags("gem_level_minion")),
                Mod("gem_level_projectile", "suffix", 1, 75, 3, "+# to Level of all Projectile Skills", am_pool.family_tags("gem_level_projectile")),
                Mod("cast_speed", "suffix", 1, 66, 20, "#% increased Cast Speed", am_pool.family_tags("cast_speed")),
            ]
            return it

        # Sibilant Catalyst (caster) to Q34%: takes exactly 17 catalysts (saving 3 vs Q40%),
        # scales +3 Spell -> +4, Spell Damage 45 -> 60, Cast Speed 20 -> 26,
        # and does NOT scale +3 Minion, +3 Projectile, Mana, or Spirit!
        it_sib = make_breach_amulet()
        self.assertEqual(it_sib.max_quality, 40)
        q_target = catalyst_quality_breakpoint(3, 4)
        self.assertEqual(q_target, 34)
        self.assertTrue(cr.op_catalyst(it_sib, {"name": "Sibilant Catalyst", "target": q_target}))
        self.assertEqual(it_sib.quality, 34.0)
        self.assertEqual(it_sib.quality_tag, "caster")
        self.assertAlmostEqual(it_sib.cost, 17 * 15.0, places=6)
        by_fam_sib = {m.family: it_sib.scaled_value(m) for m in it_sib.mods}
        self.assertEqual(by_fam_sib["gem_level_spell"], 4)
        self.assertEqual(by_fam_sib["spelldamage"], 60)       # floor(45 * 1.34) = 60
        self.assertEqual(by_fam_sib["cast_speed"], 26)        # floor(20 * 1.34) = 26
        self.assertEqual(by_fam_sib["gem_level_minion"], 3)   # NOT caster!
        self.assertEqual(by_fam_sib["gem_level_projectile"], 3)
        self.assertEqual(by_fam_sib["mana"], 180)             # NOT caster!
        self.assertEqual(by_fam_sib["spirit"], 50)            # NO catalyst tag!

        # Neural Catalyst (mana) to Q34%: scales Mana 180 -> 241,
        # and does NOT scale +3 Spell, +3 Minion, Spell Damage, Cast Speed, or Spirit!
        it_neu = make_breach_amulet()
        self.assertTrue(cr.op_catalyst(it_neu, {"name": "Neural Catalyst", "target": q_target}))
        self.assertEqual(it_neu.quality_tag, "mana")
        self.assertAlmostEqual(it_neu.cost, 17 * 12.0, places=6)
        by_fam_neu = {m.family: it_neu.scaled_value(m) for m in it_neu.mods}
        self.assertEqual(by_fam_neu["mana"], 241)             # floor(180 * 1.34) = 241
        self.assertEqual(by_fam_neu["gem_level_spell"], 3)    # NOT mana!
        self.assertEqual(by_fam_neu["gem_level_minion"], 3)   # NOT mana!
        self.assertEqual(by_fam_neu["spelldamage"], 45)       # NOT mana!
        self.assertEqual(by_fam_neu["cast_speed"], 20)        # NOT mana!
        self.assertEqual(by_fam_neu["spirit"], 50)

        # Necrotic Catalyst (minion) to Q34%: takes 17 catalysts (vs 20 for Q40%),
        # scales +3 Minion -> +4, and does NOT scale +3 Spell, Mana, Cast Speed, or Spirit!
        it_nec = make_breach_amulet()
        self.assertTrue(cr.op_catalyst(it_nec, {"name": "Necrotic Catalyst", "target": q_target}))
        self.assertEqual(it_nec.quality_tag, "minion")
        self.assertAlmostEqual(it_nec.cost, 17 * 18.0, places=6)
        by_fam_nec = {m.family: it_nec.scaled_value(m) for m in it_nec.mods}
        self.assertEqual(by_fam_nec["gem_level_minion"], 4)
        self.assertEqual(by_fam_nec["gem_level_spell"], 3)    # NOT minion!
        self.assertEqual(by_fam_nec["mana"], 180)
        self.assertEqual(by_fam_nec["cast_speed"], 20)
        self.assertEqual(by_fam_nec["spirit"], 50)

        # 3. Catalysing Exaltation weight boost respects Sibilant/Neural/Necrotic/Carapace tag separation!
        it_empty = Item("Solar Amulet", 82, am_pool)
        it_empty.rarity = "rare"
        d_plain = exact_add_distribution(it_empty, side="suffix")
        d_sib = exact_add_distribution(it_empty, side="suffix", bias_tag="caster", quality=20)
        d_neu = exact_add_distribution(it_empty, side="suffix", bias_tag="mana", quality=20)
        d_nec = exact_add_distribution(it_empty, side="suffix", bias_tag="minion", quality=20)

        def p_fam(dist, fam):
            return sum(d["prob"] for d in dist if d["family"] == fam)

        # Sibilant boosts gem_level_spell, NOT gem_level_minion or manaregeneration
        self.assertGreater(p_fam(d_sib, "gem_level_spell"), p_fam(d_plain, "gem_level_spell") * 3.0)
        self.assertLess(p_fam(d_sib, "gem_level_minion"), p_fam(d_plain, "gem_level_minion"))
        self.assertLess(p_fam(d_sib, "manaregeneration"), p_fam(d_plain, "manaregeneration"))
        # Neural boosts manaregeneration, NOT gem_level_spell or gem_level_minion
        self.assertGreater(p_fam(d_neu, "manaregeneration"), p_fam(d_plain, "manaregeneration") * 2.0)
        self.assertLess(p_fam(d_neu, "gem_level_spell"), p_fam(d_plain, "gem_level_spell"))
        self.assertLess(p_fam(d_neu, "gem_level_minion"), p_fam(d_plain, "gem_level_minion"))
        # Necrotic boosts gem_level_minion, NOT gem_level_spell or manaregeneration
        self.assertGreater(p_fam(d_nec, "gem_level_minion"), p_fam(d_plain, "gem_level_minion") * 4.0)
        self.assertLess(p_fam(d_nec, "gem_level_spell"), p_fam(d_plain, "gem_level_spell"))
        self.assertLess(p_fam(d_nec, "manaregeneration"), p_fam(d_plain, "manaregeneration"))

        # Raw "defences" tag in a pool JSON also matches Carapace ("defence") in candidates/exact_add_distribution
        raw_def_pool = Pool({
            "prefixes": [
                {"family": "es", "text": "+# ES", "tags": ["defences"], "tiers": [[1, 70, 50, 60, 1000]]},
                {"family": "life", "text": "+# Life", "tags": ["life"], "tiers": [[1, 70, 50, 60, 1000]]},
            ],
            "suffixes": [],
        })
        it_def = Item("Solar Amulet", 82, raw_def_pool)
        it_def.rarity = "rare"
        d_def = exact_add_distribution(it_def, side="prefix", bias_tag="defence", quality=20)
        self.assertAlmostEqual(p_fam(d_def, "es"), 5.0 / 6.0, places=10)

        # High-ilvl Breach Ring (ilvl 90, base gain=1) reaches full 60% cap cleanly without hitting 50-use loop limit
        it_br60 = Item("Breach Ring", 90, self.pool)
        it_br60.rarity = "rare"
        it_br60.mods.append(Mod("breach_max_quality", "prefix", 0, 72, 20, "+# Max Q", [], crafted=True, fractured=True, max_quality_bonus=20))
        cr_br = Crafter({}, self.pool, None, {"Reaver Catalyst": 10.0}, rng=random.Random(1))
        self.assertTrue(cr_br.op_catalyst(it_br60, {"name": "Reaver Catalyst", "per_use": 1}))
        self.assertEqual(it_br60.quality, 60.0)

    def test_patch_1_0_1_two_fractured_same_side_deterministic_annul_and_essence(self):
        """k47: On a full 3/3 side with 2 Fractured mods + 1 unfractured (ordinary OR Desecrated) mod,
        Sinistral/Dextral Annulment and same-side Perfect Essences deterministically (100%) target the lone unfractured mod."""
        prices = {
            "Orb of Annulment": 15.0,
            "Omen of Sinistral Annulment": 80.0,
            "Omen of Dextral Annulment": 80.0,
            "Omen of Sinistral Crystallisation": 150.0,
            "Omen of Dextral Crystallisation": 150.0,
            "Swift Alloy": 40.0,
            "Essence of Hysteria": 60.0,
            "Perfect Essence of the Mind": 45.0,
            "Runic Alloy": 30.0,
        }

        # 1. Full 3/3 Suffixes: 2 Fractured + 1 unfractured (ordinary, revealed Desecrated, AND unrevealed Desecrated)
        for lone_mod_fn in (
            lambda: Mod("ltng_res", "suffix", 1, 82, 42, "Ltng"),
            lambda: Mod("hyb_ltng_chaos", "suffix", 0, 65, 15, "Ltng/Chaos", desecrated=True),
            lambda: Mod("__unrevealed__", "suffix", 0, 1, 0, "Unrevealed Desecrated", desecrated=True, unrevealed=True),
        ):
            for seed in range(25):
                cr = Crafter({}, self.pool, None, prices, rng=random.Random(seed))
                # 1a. Dextral Annulment via `side="suffix"` AND via `omen="Omen of Dextral Annulment"`
                for step in ({"side": "suffix"}, {"omen": "Omen of Dextral Annulment"}):
                    it = Item("Gold Ring", 82, self.pool)
                    it.rarity = "rare"
                    it.mods = [
                        Mod("life", "prefix", 1, 54, 120, "Life"),
                        Mod("mana", "prefix", 1, 75, 165, "Mana"),
                        Mod("evasion", "prefix", 1, 70, 210, "Evasion"),
                        Mod("fire_res", "suffix", 1, 82, 42, "Fire", fractured=True),
                        Mod("cold_res", "suffix", 1, 82, 42, "Cold", fractured=True),
                        lone_mod_fn(),
                    ]
                    self.assertTrue(cr.op_annul(it, step))
                    self.assertEqual(len(it.side("prefix")), 3)
                    self.assertEqual({m.family for m in it.side("suffix")}, {"fire_res", "cold_res"})
                    self.assertFalse(it.has_desecrated())
                    self.assertAlmostEqual(it.cost, 15.0 + 80.0, places=6)

                # 1b. Same-side Perfect/Corrupted Suffix Essence (Swift Alloy) WITHOUT Crystallisation Omen
                it_e = Item("Gold Ring", 82, self.pool)
                it_e.rarity = "rare"
                it_e.mods = [
                    Mod("life", "prefix", 1, 54, 120, "Life"),
                    Mod("mana", "prefix", 1, 75, 165, "Mana"),
                    Mod("evasion", "prefix", 1, 70, 210, "Evasion"),
                    Mod("fire_res", "suffix", 1, 82, 42, "Fire", fractured=True),
                    Mod("cold_res", "suffix", 1, 82, 42, "Cold", fractured=True),
                    lone_mod_fn(),
                ]
                self.assertTrue(cr.op_essence(it_e, {"name": "Swift Alloy"}))
                self.assertEqual(len(it_e.side("prefix")), 3)
                self.assertEqual({m.family for m in it_e.side("suffix")}, {"fire_res", "cold_res", "attack_speed"})
                self.assertFalse(it_e.has_desecrated())
                self.assertTrue(it_e.has_crafted())
                # NO Dextral Crystallisation Omen charged!
                self.assertAlmostEqual(it_e.cost, 40.0, places=6)

        # 2. Full 3/3 Prefixes: 2 Fractured + 1 unfractured (ordinary AND Desecrated)
        for lone_p_fn in (
            lambda: Mod("evasion", "prefix", 1, 70, 210, "Evasion"),
            lambda: Mod("minion_dmg_hit", "prefix", 0, 65, 20, "Minion Dmg", desecrated=True),
        ):
            for seed in range(25):
                cr = Crafter({}, self.pool, None, prices, rng=random.Random(seed))
                for step in ({"side": "prefix"}, {"omen": "Omen of Sinistral Annulment"}):
                    it_p = Item("Gold Ring", 82, self.pool)
                    it_p.rarity = "rare"
                    it_p.mods = [
                        Mod("life", "prefix", 1, 54, 120, "Life", fractured=True),
                        Mod("mana", "prefix", 1, 75, 165, "Mana", fractured=True),
                        lone_p_fn(),
                        Mod("fire_res", "suffix", 1, 82, 42, "Fire"),
                        Mod("cold_res", "suffix", 1, 82, 42, "Cold"),
                        Mod("ltng_res", "suffix", 1, 82, 42, "Ltng"),
                    ]
                    self.assertTrue(cr.op_annul(it_p, step))
                    self.assertEqual({m.family for m in it_p.side("prefix")}, {"life", "mana"})
                    self.assertEqual(len(it_p.side("suffix")), 3)
                    self.assertFalse(it_p.has_desecrated())
                    self.assertAlmostEqual(it_p.cost, 15.0 + 80.0, places=6)

                # Same-side Prefix Perfect Essence (Perfect Essence of the Mind) WITHOUT Crystallisation Omen
                it_pe = Item("Gold Ring", 82, self.pool)
                it_pe.rarity = "rare"
                it_pe.mods = [
                    Mod("life", "prefix", 1, 54, 120, "Life", fractured=True),
                    Mod("mana", "prefix", 1, 75, 165, "Mana", fractured=True),
                    lone_p_fn(),
                    Mod("fire_res", "suffix", 1, 82, 42, "Fire"),
                    Mod("cold_res", "suffix", 1, 82, 42, "Cold"),
                    Mod("ltng_res", "suffix", 1, 82, 42, "Ltng"),
                ]
                self.assertTrue(cr.op_essence(it_pe, {"name": "Perfect Essence of the Mind"}))
                self.assertEqual({m.family for m in it_pe.side("prefix")}, {"life", "mana", "maximummanaincreasepercent"})
                self.assertEqual(len(it_pe.side("suffix")), 3)
                self.assertFalse(it_pe.has_desecrated())
                self.assertAlmostEqual(it_pe.cost, 45.0, places=6)

        # 3. Cross-side Dextral Crystallisation: 2/3 Prefixes + 3/3 Suffixes (2 Fractured + 1 unfractured)
        #    + Prefix Essence (`Runic Alloy`) -> 100% removes lone unfractured Suffix and fills 3rd Prefix!
        for seed in range(20):
            cr_x = Crafter({}, self.pool, None, prices, rng=random.Random(seed))
            it_x = Item("Gold Ring", 82, self.pool)
            it_x.rarity = "rare"
            it_x.mods = [
                Mod("life", "prefix", 1, 54, 120, "Life"),
                Mod("mana", "prefix", 1, 75, 165, "Mana"),
                Mod("fire_res", "suffix", 1, 82, 42, "Fire", fractured=True),
                Mod("cold_res", "suffix", 1, 82, 42, "Cold", fractured=True),
                Mod("hyb_ltng_chaos", "suffix", 0, 65, 15, "Ltng/Chaos", desecrated=True),
            ]
            self.assertTrue(cr_x.op_essence(it_x, {"name": "Runic Alloy", "omen": "Omen of Dextral Crystallisation"}))
            self.assertEqual({m.family for m in it_x.side("prefix")}, {"life", "mana", "runic_ward"})
            self.assertEqual({m.family for m in it_x.side("suffix")}, {"fire_res", "cold_res"})
            self.assertAlmostEqual(it_x.cost, 30.0 + 150.0, places=6)

        # 4. All 3 mods Fractured on target side -> both Annulment and same-side Perfect Essence blocked (0 cost)
        it_all3 = Item("Gold Ring", 82, self.pool)
        it_all3.rarity = "rare"
        it_all3.mods = [
            Mod("life", "prefix", 1, 54, 120, "Life"),
            Mod("fire_res", "suffix", 1, 82, 42, "Fire", fractured=True),
            Mod("cold_res", "suffix", 1, 82, 42, "Cold", fractured=True),
            Mod("ltng_res", "suffix", 1, 82, 42, "Ltng", fractured=True),
        ]
        cr_blk = Crafter({}, self.pool, None, prices, rng=random.Random(1))
        self.assertFalse(cr_blk.op_annul(it_all3, {"omen": "Omen of Dextral Annulment"}))
        self.assertFalse(cr_blk.op_essence(it_all3, {"name": "Swift Alloy"}))
        self.assertEqual(it_all3.cost, 0.0)


if __name__ == "__main__":
    unittest.main()
