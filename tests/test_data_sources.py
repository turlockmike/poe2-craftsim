"""Adapters for Craft of Exile 2 and poe2db mod pools."""
import random
import unittest

import _bootstrap  # noqa: F401
from poe2_craftsim.coe2 import Coe2Database, parse_coe2_json
from poe2_craftsim.model import (
    Item,
    Pool,
)
from support import RingPoolTestCase


class DataSourcesTests(RingPoolTestCase):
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


if __name__ == "__main__":
    unittest.main()
