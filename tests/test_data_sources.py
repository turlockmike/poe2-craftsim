"""Adapters for Craft of Exile 2 and poe2db mod pools."""
import json
import os
import random
import unittest

import _bootstrap  # noqa: F401
from poe2_craftsim.coe2 import Coe2Database, parse_coe2_json
from poe2_craftsim.exact import exact_desecrate_hit_prob, exact_double_exalt_hit_prob
from poe2_craftsim.model import (
    Item,
    Mod,
    Pool,
)
from poe2_craftsim.ops import Crafter
from poe2_craftsim.poe2db import poe2db_slot_to_pool_dict
from poe2_craftsim.well import draw_offer
from support import ROOT, RingPoolTestCase


class DataSourcesTests(RingPoolTestCase):
    def test_coe2_wrapper_and_slot_ingest(self):
        synthetic = 'poecd={"bases":{"seq":[{"id_base":"2","name_base":"Amulet"}]},"bitems":{"seq":[{"id_bitem":"23","id_base":"2","name_bitem":"Solar Amulet"}]},"modifiers":{"seq":[{"id_modifier":"101","affix":"prefix","modgroup":"IncreasedLife","name_modifier":"+# to maximum Life","mtypes":"|1|"},{"id_modifier":"102","affix":"suffix","modgroup":"AllRes","name_modifier":"+#% to all Elemental Resistances","mtypes":"|2|"}]},"mtypes":{"seq":[{"id_mtype":"1","name_mtype":"Life"},{"id_mtype":"2","name_mtype":"Resistance"}]},"modbases":{"101":["2"],"102":["2"]},"tiers":{"101":{"2":[{"ilvl":"1","weighting":"1000","nvalues":"[[10,19]]"},{"ilvl":"54","weighting":"1000","nvalues":"[[100,119]]"}]},"102":{"2":[{"ilvl":"68","weighting":"500","nvalues":"[[15,16]]"}]}}};'
        data = parse_coe2_json(synthetic)
        db = Coe2Database(data)
        pool_dict = db.export_slot_pool("Solar Amulet", max_ilvl=82)
        self.assertEqual(len(pool_dict["prefixes"]), 1)
        self.assertEqual(len(pool_dict["suffixes"]), 1)
        self.assertEqual(pool_dict["prefixes"][0]["tiers"][-1], [1, 54, 100, 119, 1000])
        self.assertEqual(pool_dict["prefixes"][0]["group"], "IncreasedLife")
        self.assertIn("Solar Amulet", pool_dict["bases"])
        # Exported pool must plug straight into Pool + Item
        p = Pool(pool_dict)
        it = Item("Solar Amulet", 82, p)
        it.rarity = "rare"
        self.assertEqual(len(it.candidates("prefix")), 2)

    def test_poe2db_slot_to_pool_adapter(self):
        """poe2db_slot_to_pool_dict handles em-dash ranges, gem-level splitting, desecrated schema, and Essences."""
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

    def test_mods_split_from_one_game_group_still_exclude_each_other(self):
        """The adapter names each `+# to Level of all ... Skills` mod separately, but the game allows only one.

        Pool: 3 skill mods (weight 100 each, one group) and Strength (weight 100).
        """
        tier = {"ilvl": 1, "weight": 100}
        slot = {
            "prefix": [],
            "suffix": [
                {"family": "IncreaseSocketedGemLevel", "tags": [], "tiers": [
                    {**tier, "str": f"+1 to Level of all {kind} Skills"} for kind in ("Spell", "Minion", "Melee")
                ]},
                {"family": "Strength", "tags": [], "tiers": [{**tier, "str": "+(5\u20148) to Strength"}]},
            ],
            "desecrated_suffix": [
                {"ilvl": 65, "weight": 1, "lord": "of Ulaman", "tags": [], "family": "IncreaseSocketedGemLevel",
                 "str": "+1 to Level of all Skills"},
            ],
            "essence": [
                {"gen": "suffix", "ilvl": 1, "name": "Greater Essence of Tests", "family": "IncreaseSocketedGemLevel",
                 "str": "+2 to Level of all Minion Skills"},
            ],
        }
        pool = Pool(poe2db_slot_to_pool_dict(slot, "Amulet"))

        def item(*families, rarity="rare"):
            it = Item("Solar Amulet", 82, pool)
            it.rarity = rarity
            it.mods = [Mod(f, "suffix", 1, 1, 1, f) for f in families]
            return it

        held = item("gem_level_spell")
        self.assertEqual([f["family"] for f, _, _ in held.candidates("suffix")], ["strength"])
        self.assertEqual([e["family"] for e in held.desecrated_candidates("suffix")], ["strength"])
        blocked = item().candidates("suffix", blocked_families={"gem_level_melee"})
        self.assertEqual([f["family"] for f, _, _ in blocked], ["strength"])

        # Two draws for Minion: 1/4 at once; after Strength (1/4) it is 1/3; after another skill mod it is gone.
        p = exact_double_exalt_hit_prob(item(), lambda e: e["family"] == "gem_level_minion", side="suffix")
        self.assertAlmostEqual(p, 1 / 4 + 1 / 4 * 1 / 3, places=12)

        # Three Well choices, but only two groups: Strength always shows, and one of the four skill mods.
        entries = item().desecrated_candidates("suffix", include_normal=True, lich_weight=100)
        self.assertEqual(len(entries), 5)
        for seed in range(20):
            offer = draw_offer(entries, 3, random.Random(seed))
            self.assertEqual(len(offer), 2)
            self.assertIn("strength", [o["family"] for o in offer])
        self.assertAlmostEqual(exact_desecrate_hit_prob(entries, lambda e: e["family"] == "gem_level_minion"), 1 / 4, places=12)

        # A Minion essence cannot join a Spell mod, but works on an empty item.
        crafter = Crafter({}, pool, None, {"Greater Essence of Tests": 1.0}, rng=random.Random(0))
        self.assertFalse(crafter.op_essence(item("gem_level_spell", rarity="magic"), {"name": "Greater Essence of Tests"}))
        self.assertTrue(crafter.op_essence(item(rarity="normal"), {"name": "Greater Essence of Tests"}))

    def test_family_names_never_cover_two_mod_groups(self):
        """Every slot in the golden files: a name that covers two groups would block mods that can roll."""
        for file in ("crafting_golden_v1.json", "crafting_golden_v2.json"):
            with open(os.path.join(ROOT, "tests", "golden", file), encoding="utf-8") as f:
                pools = json.load(f)["pools"]
            for name, slot in pools.items():
                pool = Pool(poe2db_slot_to_pool_dict(slot, name))
                groups = {}
                for side in ("prefixes", "suffixes"):
                    for fam in pool[side]:
                        groups.setdefault(fam["family"], set()).add(fam["group"])
                for _, _, row in pool.exclusives:
                    groups.setdefault(row["family"], set()).add(row["group"])
                self.assertEqual({k: v for k, v in groups.items() if len(v) > 1}, {}, name)
        self.assertEqual(pool.find_family("life_regen")[1]["group"], "LifeRegeneration")  # the Belt pool
        self.assertIn("flaskextraliferegeneration", {row["family"] for _, _, row in pool.exclusives})

    def test_look_alike_groups_essences_and_hidden_weights(self):
        slot = {
            "prefix": [],
            "suffix": [
                {"family": "LightningResistance", "tiers": [{"ilvl": 1, "weight": 100, "str": "+(6\u201410)% to Lightning Resistance"}]},
                {"family": "MaximumLightningResistance", "tiers": [
                    {"ilvl": 1, "weight": 1, "weight_known": False, "str": "+1% to Maximum Lightning Resistance"}]},
                {"family": "LifeLeech", "tiers": [{"ilvl": 1, "weight": 100, "str": "Leech (7\u20147.9)% of Physical Attack Damage as Life"}]},
            ],
            "perfect_essence": [
                {"gen": "suffix", "ilvl": 72, "name": "Perfect Essence of Tests", "family": "IncreasedCastSpeed|IncreasedAttackSpeed",
                 "str": "(7\u20149)% increased Attack Speed"},
                {"gen": "suffix", "ilvl": 65, "name": "Essence of the Abyss", "family": "AbyssMark", "str": "Bears the Mark"},
            ],
        }
        pool = Pool(poe2db_slot_to_pool_dict(slot, "Boots (INT)"))
        self.assertEqual([f["family"] for f in pool.suffixes], ["ltng_res", "maximumlightningresistance", "lifeleech"])
        self.assertEqual(pool.find_family("lifeleech")[1]["tiers"][0][2:4], [7, 8])  # rounded, not cut off
        self.assertTrue(pool.has_hidden_weights)
        it = Item("Silk Slippers", 82, pool)
        self.assertIn("hidden_weights", it.estimates())
        self.assertEqual(list(pool.essences), ["Perfect Essence of Tests"])
        essence = pool.essences["Perfect Essence of Tests"]
        self.assertTrue(essence["replaces"])
        self.assertEqual(pool.groups_of(essence["family"]), {"IncreasedCastSpeed", "IncreasedAttackSpeed"})


if __name__ == "__main__":
    unittest.main()
