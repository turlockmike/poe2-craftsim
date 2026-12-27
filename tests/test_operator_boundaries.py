"""Exact boundaries of single comparisons and products, each with an expected value worked out by hand."""
import random
import unittest
from unittest import mock

import _bootstrap  # noqa: F401
from poe2_craftsim.exact import TargetMod, exact_double_exalt_hit_prob
from poe2_craftsim.mdp import _make_representative_item
from poe2_craftsim.model import Item, Mod, Pool, catalyst_expected_gain
from poe2_craftsim.ops import Crafter
from support import RingPoolTestCase

PRICES = {
    "Preserved Collarbone": 10.0,
    "Omen of Light": 100.0,
    "Orb of Annulment": 1000.0,
}


class OperatorBoundaryTests(RingPoolTestCase):
    def crafter(self, recipe=None, seed=0):
        return Crafter(recipe or {}, self.pool, None, dict(PRICES), rng=random.Random(seed))

    def rare_ring(self):
        it = Item("Gold Ring", 82, self.pool)
        it.rarity = "rare"
        return it

    def test_start_rarity_is_inferred_from_the_number_of_mods(self):
        """0 mods is normal, a Magic item holds at most 2 mods, 3 or more must be Rare."""
        families = ["life", "fire_res", "mana"]
        for count, rarity in enumerate(["normal", "magic", "magic", "rare"]):
            mods = [{"family": f} for f in families[:count]]
            it = self.crafter({"start": {"base": "Gold Ring", "ilvl": 82, "mods": mods}}).start()
            self.assertEqual(it.rarity, rarity, count)

    def test_catalyst_bias_override_scales_with_quality(self):
        """An override is quoted at 20% quality, so 6x at 10% quality is 6 * 10 / 20 = 3x."""
        for recipe, step in (({}, {"bias": 6}), ({"cat_exalt_bias": 6}, {})):
            it = self.rare_ring()
            it.quality, it.quality_tag = 10, "fire"
            with mock.patch.object(it, "roll", wraps=it.roll) as roll:
                self.assertTrue(self.crafter(recipe).op_cat_exalt(it, step))
            self.assertEqual(roll.call_args.kwargs["bias"], 3.0)
            self.assertEqual(roll.call_args.kwargs["bias_tag"], "fire")

    def test_expected_catalyst_gain_by_item_level(self):
        """round(30 * e^(-ilvl / 30) - 0.3), at least 1; a gain of 1 has a 20% chance to be 2."""
        for ilvl, gain in (
            (30, 11.0),   # 30 / e - 0.3 = 10.74
            (82, 2.0),    # 30 * e^-2.733 - 0.3 = 1.65
            (100, 1.2),   # 30 * e^-3.333 - 0.3 = 0.77 -> 1, so 0.8 * 1 + 0.2 * 2
        ):
            self.assertEqual(catalyst_expected_gain(ilvl), gain)

    def test_double_exalt_adds_only_as_many_mods_as_there_are_open_slots(self):
        """Greater Exaltation on a 3-prefix, 1-suffix ring adds 2 mods; with one slot left it adds 1."""
        start = [("life", "prefix"), ("mana", "prefix"), ("evasion", "prefix"), ("fire_res", "suffix"), ("str", "suffix")]
        for have, final in ((4, 6), (5, 6)):
            it = self.rare_ring()
            it.mods = [Mod(f, s, 1, 1, 1, f) for f, s in start[:have]]
            self.assertTrue(self.crafter().op_exalt(it, {"double": True}))
            self.assertEqual(it.nmods(), final)

    def test_well_of_souls_takes_the_preferred_family_when_offered(self):
        """Amanamu has exactly 3 ring prefixes, so all 3 are always offered and the preference always wins."""
        names = [o[0] for o in self.pool.desecrated["amanamu"]["prefix"]]
        self.assertEqual(len(names), 3)
        for prefer in names:
            for seed in range(5):
                it = self.rare_ring()
                step = {"side": "prefix", "pool": "amanamu", "prefer": [prefer]}
                self.assertTrue(self.crafter(seed=seed).op_desecrate(it, step))
                self.assertEqual([m.family for m in it.mods], [prefer])

    def test_omen_of_light_retries_are_counted_exactly(self):
        """A target that is never offered costs (retries + 1) bones and `retries` Omen of Light + Annul pairs."""
        for retries in (0, 1, 3):
            it = self.rare_ring()
            step = {"side": "prefix", "pool": "amanamu", "prefer": ["not a real family"], "light_retries": retries}
            self.assertTrue(self.crafter().op_desecrate(it, step))
            self.assertEqual(it.cost, (retries + 1) * 10.0 + retries * (100.0 + 1000.0))
            self.assertEqual([m.desecrated for m in it.mods], [True])

    def test_representative_item_marks_one_junk_mod_as_desecrated(self):
        """`desec_state` 1 marks the last junk mod on a side as desecrated and no other on that side."""
        targets = [TargetMod("life", "prefix", ("life",))]
        for state, flags in (
            ((2, 0, 2, 0, 1), [False, True]),
            ((2, 0, 2, 0, 0), [False, False]),
            ((2, 0, 0, 3, 1), [False, False, True]),
        ):
            it = _make_representative_item("Gold Ring", 82, self.pool, targets, state)
            self.assertEqual([m.desecrated for m in it.mods], flags, state)

    def test_only_a_rarity_suffix_of_15_or_more_is_a_good_suffix(self):
        for family, side, value, good in (
            ("rarity_s", "suffix", 14, 0),
            ("rarity_s", "suffix", 15, 1),
            ("rarity_p", "prefix", 19, 0),
        ):
            it = self.rare_ring()
            it.mods = [Mod(family, side, 1, 40, value, family)]
            self.assertEqual(it.features()["good_suffix"], good, (family, value))

    def test_side_split_after_the_only_prefix_family_is_used_up(self):
        """Prefix pool {P}, suffix pool {A, B}, equal weights, 50/50 side split, target A.

        First draw hits A: 1/2 * 1/2 = 1/4.
        First draw P (1/2): P's family is used up, so only suffixes are left: A is 1/2.
        First draw B (1/4): a prefix is still possible, so A needs the suffix side: 1/2.
        Total 1/4 + 1/2 * 1/2 + 1/4 * 1/2 = 5/8.
        """
        def fam(name):
            return {"family": name, "text": name, "tags": [], "tiers": [[1, 1, 1, 1, 100]]}

        pool = Pool({"prefixes": [fam("P")], "suffixes": [fam("A"), fam("B")]})
        it = Item("Gold Ring", 82, pool)
        it.rarity = "rare"
        p = exact_double_exalt_hit_prob(it, lambda e: e["family"] == "A", side_split=True)
        self.assertAlmostEqual(p, 5 / 8, places=12)


if __name__ == "__main__":
    unittest.main()
