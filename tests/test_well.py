"""The Well of Souls model: exact odds against random draws, and what each kind of bone may offer."""
import random
import unittest

import _bootstrap  # noqa: F401
from poe2_craftsim.model import Item, Mod, Pool, mod_groups
from poe2_craftsim.ops import Crafter
from poe2_craftsim.well import Well
from support import RingPoolTestCase


def small_pool(lord_mods, ordinary=5):
    """`lord_mods` Ulaman suffixes and `ordinary` normal suffixes of equal weight."""
    suffixes = [{"family": f"n{i}", "group": f"N{i}", "text": f"n{i} #", "tags": [], "tiers": [[1, 1, 1, 2, 100]]} for i in range(ordinary)]
    rows = [[f"u{i}", f"u{i} #", 1, 2] for i in range(lord_mods)]
    return Pool({"prefixes": [], "suffixes": suffixes, "desecrated": {"ulaman": {"suffix": rows, "prefix": []}}})


def rare(pool, ilvl=82, base="Gold Ring"):
    it = Item(base, ilvl, pool)
    it.rarity = "rare"
    return it


class WellTests(RingPoolTestCase):
    def assert_draws_match_exact_odds(self, well, is_hit, trials=5000):
        rng = random.Random(7)
        seen = sum(any(is_hit(e) for e in well.draw(rng)) for _ in range(trials)) / trials
        self.assertAlmostEqual(well.hit_prob(is_hit), seen, delta=0.025)

    def test_plain_bone_offers_one_exclusive_mod_and_each_other_choice_is_one_8_percent_of_the_time(self):
        well = Well(rare(self.pool), "suffix")
        rng, counts = random.Random(3), {1: 0, 2: 0, 3: 0}
        for _ in range(5000):
            offer = well.draw(rng)
            self.assertEqual(len(offer), 3)
            counts[sum(e["is_lich"] for e in offer)] += 1
        for n, share in ((1, 0.8464), (2, 0.1472), (3, 0.0064)):
            self.assertAlmostEqual(counts[n] / 5000, share, delta=0.02)
        self.assertEqual(well.hit_prob(lambda e: e["is_lich"]), 1.0)
        self.assertEqual(well.estimates(), {"well_split", "hidden_weights"})

    def test_exact_odds_match_random_draws(self):
        item = rare(self.pool)
        item.mods.append(Mod("str", "suffix", 1, 74, 31, "+# to Strength"))
        for lord in (None, "ulaman", "amanamu", "kurgal"):
            for side, families in (("suffix", {"fire_res", "hyb_cold_chaos", "skill_speed"}), ("prefix", {"life", "shock_mag"})):
                with self.subTest(lord=lord, side=side):
                    self.assert_draws_match_exact_odds(Well(item, side, lord), lambda e, f=families: e["family"] in f)

    def test_offers_never_share_a_mod_group(self):
        rng = random.Random(5)
        for lord in (None, "ulaman", "kurgal"):
            for _ in range(500):
                groups = [g for e in Well(rare(self.pool), "suffix", lord).draw(rng) for g in mod_groups(e)]
                self.assertEqual(len(groups), len(set(groups)))

    def test_lord_with_fewer_than_3_mods_is_filled_with_ordinary_ones(self):
        for lord_mods in (1, 2):
            well = Well(rare(small_pool(lord_mods)), "suffix", "ulaman")
            self.assertEqual(well.hit_prob(lambda e: e["family"] == "u0"), 1.0)
            # 3 - lord_mods draws from 5 equal ordinary mods
            self.assertAlmostEqual(well.hit_prob(lambda e: e["family"] == "n0"), (3 - lord_mods) / 5, places=12)
            self.assert_draws_match_exact_odds(well, lambda e: e["family"] == "n0")
            self.assertEqual(well.estimates(), {"lord_fill"})

    def test_lord_estimates(self):
        self.assertEqual(Well(rare(small_pool(3)), "suffix", "ulaman").estimates(), set())
        self.assertEqual(Well(rare(small_pool(4)), "suffix", "ulaman").estimates(), {"hidden_weights"})
        # Two mods of one group: 3 groups are certain to show, but which of the two does depends on their weights.
        pool = small_pool(4)
        pool.exclusives[0][2]["group"] = pool.exclusives[1][2]["group"] = "same"
        for row, e in zip(pool.desecrated["ulaman"]["suffix"], pool.exclusives, strict=True):
            row += [65, 0, [], e[2]["group"]]
        well = Well(rare(Pool(pool.raw)), "suffix", "ulaman")
        self.assertEqual(well.estimates(), {"hidden_weights"})
        self.assertAlmostEqual(well.hit_prob(lambda e: e["family"] == "u0"), 0.5)
        self.assertAlmostEqual(Well(rare(small_pool(4)), "suffix", "ulaman").hit_prob(lambda e: e["family"] == "u0"), 0.75)

    def test_below_level_65_only_ordinary_mods_and_no_estimate(self):
        well = Well(rare(self.pool, ilvl=64), "suffix")
        self.assertFalse(well.exclusive)
        self.assertEqual(well.estimates(), set())

    def test_echoes_reroll_the_whole_offer(self):
        well = Well(rare(small_pool(4)), "suffix", "ulaman")
        self.assertAlmostEqual(well.hit_prob(lambda e: e["family"] == "u0", echoes=1), 1 - 0.25 ** 2, places=12)

    def test_engine_uses_the_same_model(self):
        """A crafted item gets the wanted mod as often as the exact odds say."""
        hits, trials = 0, 2000
        rng = random.Random(11)
        crafter = Crafter({}, self.pool, None, self.prices, rng=rng)
        step = {"side": "suffix", "prefer": ["fire_res"]}
        for _ in range(trials):
            it = rare(self.pool)
            self.assertTrue(crafter.op_desecrate(it, step))
            hits += it.mods[0].family == "fire_res"
        exact = Well(rare(self.pool), "suffix").hit_prob(lambda e: e["family"] == "fire_res")
        self.assertAlmostEqual(hits / trials, exact, delta=0.035)
        self.assertLessEqual({"well_split", "hidden_weights"}, crafter.estimates)

    def test_lord_omens_do_not_work_on_ribs_craniums_and_gnawed_bones(self):
        crafter = Crafter({}, self.pool, None, self.prices)
        for bone, ilvl in (("Preserved Rib", 82), ("Preserved Cranium", 82), ("Gnawed Collarbone", 60)):
            it = rare(self.pool, ilvl)
            self.assertFalse(crafter.op_desecrate(it, {"bone": bone, "side": "suffix", "pool_omen": "Omen of the Sovereign"}))
            self.assertEqual((it.mods, it.cost), ([], 0.0))

    def test_removed_options_say_so(self):
        crafter = Crafter({}, self.pool, None, self.prices)
        for step in ({"include_normal": False}, {"lich_weight": 2500}):
            with self.assertRaisesRegex(SystemExit, "estimates.py"):
                crafter.op_desecrate(rare(self.pool), step)
        with self.assertRaisesRegex(SystemExit, "estimates.py"):
            Crafter({"lich_weight": 2500}, self.pool, None, self.prices)


if __name__ == "__main__":
    unittest.main()
