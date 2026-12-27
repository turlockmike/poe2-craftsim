"""The shipped data/ring_pool.json: built from mod data, mod groups included."""
import json
import os
import runpy
import unittest
from pathlib import Path

import _bootstrap  # noqa: F401
from poe2_craftsim.model import CATALYST_TAG_MAP, Item, Mod, load_json
from poe2_craftsim.odds import exact_add_distribution
from poe2_craftsim.well import Well
from support import ROOT, RingPoolTestCase

GOLDEN = Path(ROOT) / "tests" / "golden" / "crafting_golden_v1.json"


def ring(pool, *families, ilvl=82):
    it = Item("Gold Ring", ilvl, pool)
    it.rarity = "rare"
    for family in families:
        side = next((s for s, fam in pool._by_family.values() if fam["family"] == family), "suffix")
        it.mods.append(Mod(family, side, 1, 65, 1, family))
    return it


class RingPoolTests(RingPoolTestCase):
    def test_mod_tables_are_what_the_tool_builds_from_the_golden_mod_data(self):
        tool = runpy.run_path(os.path.join(ROOT, "tools", "build_ring_pool.py"))
        built = tool["build_ring_pool"](json.loads(GOLDEN.read_text(encoding="utf-8"))["pools"]["Ring"], {})
        shipped = load_json(os.path.join(ROOT, "data", "ring_pool.json"))
        for key in ("prefixes", "suffixes", "desecrated"):
            self.assertEqual(shipped[key], built[key], key)
        text = Path(ROOT, "data", "ring_pool.json").read_text(encoding="utf-8")
        self.assertEqual(tool["render"](shipped), text, "written by hand? run tools/build_ring_pool.py")

    def test_every_mod_names_its_group(self):
        raw = self.pool.raw
        rows = [*raw["prefixes"], *raw["suffixes"], *raw["bloodmarks"], *(row for _, _, row in self.pool.exclusives)]
        self.assertTrue(all(row["group"] for row in rows))
        self.assertTrue(all(set(e["groups"]) == set(e.get("outcomes") or [e["family"]]) for e in raw["essences"].values()))
        self.assertLessEqual({"life", "mana", "fire", "attribute", "speed", "caster"}, {
            tag for fam in [*raw["prefixes"], *raw["suffixes"]] for tag in fam["tags"]} & set(CATALYST_TAG_MAP.values()))

    def test_held_life_leech_leaves_3_of_4_amanamu_suffixes(self):
        well = Well(ring(self.pool, "life_leech"), "suffix", "amanamu")
        self.assertNotIn("life_leech_amt", {e["family"] for e in well.exclusive})
        self.assertAlmostEqual(well.hit_prob(lambda e: e["family"] == "skill_dur"), 3 / 4, places=12)
        self.assertAlmostEqual(
            Well(ring(self.pool), "suffix", "amanamu").hit_prob(lambda e: e["family"] == "skill_dur"), 3 / 5, places=12)

    def test_two_group_mods_exclude_both_groups_and_nothing_further(self):
        """Holding Strength|Dexterity blocks Strength and Dexterity, not Intelligence."""
        can_roll = {d["family"] for d in exact_add_distribution(ring(self.pool, "str_dex"), side="suffix")}
        self.assertFalse(can_roll & {"str", "dex"})
        self.assertIn("int", can_roll)
        held = ring(self.pool, "str").excluded_families()
        self.assertLessEqual({"str", "str_dex", "str_int"}, held)
        self.assertFalse(held & {"dex", "int", "dex_int"})

    def test_one_bone_never_offers_two_charge_ailment_mods(self):
        """Shock, Ignite and Freeze belong to different Lords but share one mod group."""
        groups = [self.pool.groups_of(f) for f in ("shock_mag", "ignite_mag", "freeze_buildup")]
        self.assertEqual(groups, [frozenset({"ElementalAilmentEffect"})] * 3)

    def test_essence_with_several_outcomes_uses_the_text_of_the_mod_it_adds(self):
        from poe2_craftsim.ops import Crafter
        it = ring(self.pool)
        it.rarity = "magic"
        self.assertTrue(Crafter({}, self.pool, None, self.prices).op_essence(it, {"name": "Greater Essence of the Infinite"}))
        self.assertIn(it.mods[0].text, {"+# to Strength", "+# to Dexterity", "+# to Intelligence"})


if __name__ == "__main__":
    unittest.main()
