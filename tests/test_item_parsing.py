"""Reading copied item text and classifying slots."""
import unittest

import _bootstrap  # noqa: F401
from poe2_craftsim.model import (
    parse_item_text,
)
from support import RingPoolTestCase


class ItemParsingTests(RingPoolTestCase):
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

    def test_bone_mods_are_read_and_marked_desecrated(self):
        it = parse_item_text("+12 to Strength and Dexterity; 5% increased Skill Speed; 15% increased amount of Life Leeched", self.pool)
        self.assertEqual([m.family for m in it.mods], ["str_dex", "skill_speed", "life_leech_amt"])
        self.assertTrue(all(m.desecrated and m.side == "suffix" for m in it.mods))
        self.assertLessEqual({"str", "dex", "life_leech"}, it.excluded_families())
        self.assertEqual(it.unread, [])

    def test_two_line_mod_is_one_mod(self):
        for text in (
            "20% increased Mana Regeneration Rate\n15% increased Light Radius",
            "15% increased Light Radius\n20% increased Mana Regeneration Rate",
            '{ Suffix Modifier "of Light" }\n20(18-22)% increased Mana Regeneration Rate\n15% increased Light Radius',
        ):
            it = parse_item_text(text, self.pool)
            self.assertEqual([(m.family, m.tier) for m in it.mods], [("light_radius", 1)])
        both = parse_item_text("60% increased Mana Regeneration Rate\n+34% to Fire Resistance", self.pool)
        self.assertEqual([m.family for m in both.mods], ["mana_regen", "fire_res"])

    def test_two_full_mods_are_not_joined_into_a_hybrid(self):
        """Helmets have Energy Shield, Mana and a hybrid of the two; only a header proves that two lines are the hybrid."""
        from poe2_craftsim import Pool, poe2db_slot_to_pool_dict

        pool = Pool(poe2db_slot_to_pool_dict({
            "prefix": [
                {"family": "LocalIncreasedEnergyShieldPercent", "tiers": [{"ilvl": 1, "str": "(80\u2014100)% increased Energy Shield", "weight": 1}]},
                {"family": "IncreasedMana", "tiers": [{"ilvl": 1, "str": "+(90\u2014110) to maximum Mana", "weight": 1}]},
                {"family": "BaseLocalDefencesAndMana", "tiers": [
                    {"ilvl": 1, "str": "(21\u201442)% increased Energy Shield+(17\u201439) to maximum Mana", "weight": 1}]},
            ],
            "suffix": [],
        }, "Helmet (INT)"))
        lines = "90% increased Energy Shield\n+100 to maximum Mana"
        self.assertEqual({m.family for m in parse_item_text(lines, pool).mods}, {"inc_es", "mana"})
        hybrid = parse_item_text('{ Prefix Modifier "x" }\n30% increased Energy Shield\n+20 to maximum Mana', pool)
        self.assertEqual([m.family for m in hybrid.mods], ["baselocaldefencesandmana"])

    def test_essence_mods_bloodmarks_and_unknown_lines(self):
        it = parse_item_text("+20% to Maximum Quality; Break 12% of Armour on Heavy Stunning an Enemy; +3 to Nonsense", self.pool)
        self.assertEqual([(m.family, m.crafted) for m in it.mods], [("breach_max_quality", True), ("armour_break_heavy_stun", False)])
        self.assertIn("bloodmark", it.mods[1].tags)
        self.assertEqual(it.unread, ["+3 to Nonsense"])
        header = "Quality (Attack Modifiers): +20% (augmented)\nRequires Level 60\nItem Level: 80\nSockets: 1\n"
        it = parse_item_text(header + "+34% to Fire Resistance", self.pool)
        self.assertEqual((it.ilvl, it.quality, it.families(), it.unread), (80, 20, {"fire_res"}, []))


if __name__ == "__main__":
    unittest.main()
