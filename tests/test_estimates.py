"""Numbers the game data lacks: kept in estimates.py, and labelled wherever a result uses them."""
import io
import os
import random
import unittest
from contextlib import redirect_stdout

import _bootstrap  # noqa: F401
from poe2_craftsim.cli import main as cli_main
from poe2_craftsim.estimates import ESTIMATES, FALLBACK_PRICES, PriceList, divine_price, explain, fallback_price
from poe2_craftsim.exact import compare_next_actions, solve_mdp
from poe2_craftsim.model import Item, Mod, load_json
from poe2_craftsim.ops import Crafter
from poe2_craftsim.poe2db import poe2db_slot_to_pool_dict
from poe2_craftsim.sim import load_prices
from support import ROOT, RingPoolTestCase

DAY3 = os.path.join(ROOT, "data", "prices_day3.json")


def run_cli(*argv):
    out = io.StringIO()
    with redirect_stdout(out):
        cli_main(list(argv))
    return out.getvalue()


class EstimateTests(RingPoolTestCase):
    def rare(self, *mods, ilvl=82):
        it = Item("Gold Ring", ilvl, self.pool)
        it.rarity = "rare"
        it.mods = [Mod(family, side, 1, 65, 1, family) for family, side in mods]
        return it

    def test_every_estimate_has_a_source_and_a_confidence(self):
        for key, e in ESTIMATES.items():
            self.assertIn(e.confidence, ("likely", "assumed"), key)
            self.assertTrue(e.text and e.source, key)
        self.assertEqual(explain([]), [])
        with_price = "\n".join(explain(["bone_side"], ["Orb of X"]))
        self.assertIn("bone_side (assumed)", with_price)
        self.assertIn("no price for: Orb of X", with_price)

    def test_engine_notes_only_the_estimates_it_used(self):
        """An Exalt with one open side rests on mod data alone; with both open, the side is an estimate."""
        full_prefixes = [("life", "prefix"), ("mana", "prefix"), ("evasion", "prefix")]
        for mods, option, expected in (
            (full_prefixes, False, set()),
            ([], False, {"side_by_weight"}),
            ([], True, {"side_split"}),
        ):
            crafter = Crafter({"side_split": option}, self.pool, None, self.prices)
            self.assertTrue(crafter.op_exalt(self.rare(*mods), {}))
            self.assertEqual(crafter.estimates, expected)

    def test_catalysts_bloodmarks_and_scaled_weights_are_estimates(self):
        def used(op, step, *mods, **recipe):
            crafter = Crafter(recipe, self.pool, None, {**self.prices, "Bloodvial of Rithva": 1.0}, rng=random.Random(3))
            it = self.rare(*mods)
            it.quality, it.quality_tag = (0, None) if op == "op_catalyst" else (20, "fire")
            self.assertTrue(getattr(crafter, op)(it, step))
            return crafter.estimates

        fire = {"name": "Xoph's Catalyst"}
        self.assertEqual(used("op_catalyst", fire), {"catalyst_gain"})
        self.assertEqual(used("op_catalyst", {**fire, "per_use": 5}), set())
        exalt = {"side": "suffix", "catalyse": True}
        self.assertEqual(used("op_exalt", exalt), {"catalyst_weight"})
        self.assertEqual(used("op_exalt", {**exalt, "bias": 5}), set())
        self.assertEqual(used("op_bloodvial", {"name": "Bloodvial of Rithva"}, ("fire_res", "suffix")), {"hidden_weights"})

        tier = {"ilvl": 1, "weight": 100, "str": "(9\u201412)% increased Cast Speed"}
        slot = {"suffix": [{"family": "IncreasedCastSpeed", "tiers": [tier]}]}
        for scale, expected in ((True, {"patch_weights"}), (False, set())):
            pool = poe2db_slot_to_pool_dict(slot, "Ring", apply_1_0_1=scale)
            self.assertEqual(Item("Gold Ring", 82, pool).estimates(), expected)

    def test_bone_without_an_omen_picks_a_side_by_estimate(self):
        crafter = Crafter({}, self.pool, None, self.prices, rng=random.Random(1))
        sides = [0, 0]
        for _ in range(1000):
            it = self.rare(ilvl=64)
            crafter.op_desecrate(it, {})
            sides[it.mods[0].side == "suffix"] += 1
        self.assertAlmostEqual(sides[0] / 1000, 0.5, delta=0.06)
        self.assertEqual(crafter.estimates, {"bone_side"})

    def test_chaos_orb_honours_the_side_split_option(self):
        """Ring suffixes outweigh prefixes, so 50/50 gives more prefixes than drawing by weight."""
        def prefixes(split):
            crafter = Crafter({"side_split": split}, self.pool, None, self.prices, rng=random.Random(2))
            n = 0
            for _ in range(4000):
                it = self.rare(("life", "prefix"))
                crafter.op_chaos(it, {})
                n += it.mods[0].side == "prefix"
            return n / 4000

        self.assertAlmostEqual(prefixes(True), 0.5, delta=0.03)
        self.assertAlmostEqual(prefixes(False), 75500 / (75500 + 91950), delta=0.03)

    def test_odds_rows_carry_their_estimates(self):
        full_prefixes = self.rare(("life", "prefix"), ("mana", "prefix"), ("evasion", "prefix"))
        rows = {r["action"]: r for r in compare_next_actions(full_prefixes, ["fire_res"], 2, self.prices)}
        self.assertEqual(rows["Exalted Orb"]["estimates"], [])
        self.assertLessEqual({"well_split", "hidden_weights"}, set(rows["Preserved Collarbone (suffix)"]["estimates"]))
        self.assertIn("catalyst_weight", next(r for a, r in rows.items() if "Catalysing" in a)["estimates"])

    def test_fallback_prices(self):
        self.assertEqual(divine_price({}), FALLBACK_PRICES["Divine Orb"])
        self.assertEqual(divine_price({"Divine Orb": 300.0}), 300.0)
        self.assertEqual(fallback_price("orb of annulment"), FALLBACK_PRICES["Orb of Annulment"])
        self.assertIsNone(fallback_price("Mirror of Kalandra"))
        prices = PriceList({"New Name": 4.0})
        self.assertEqual(prices("Old Name", "New Name"), 4.0)
        self.assertEqual(prices.missing, set())
        self.assertEqual(prices("Chaos Orb"), FALLBACK_PRICES["Chaos Orb"])
        self.assertEqual(prices.missing, {"Chaos Orb"})
        with self.assertRaises(KeyError):
            prices("Mirror of Kalandra")

    def test_solver_reports_estimates_and_missing_prices(self):
        spec = load_json(os.path.join(ROOT, "targets", "attack_ring_day3.json"))
        prices = load_prices(ROOT, spec)
        res = solve_mdp(spec, self.pool, prices, mc_rollouts=0)
        self.assertLessEqual({"catalyst_weight", "catalyst_gain"}, set(res["estimates"]))
        used = {key for row in res["policy"] for key in row["estimates"]}
        self.assertLessEqual(used, set(res["estimates"]))
        with self.assertRaisesRegex(SystemExit, "estimates.py"):
            solve_mdp({**spec, "lich_weight": 1}, self.pool, prices, mc_rollouts=0)

    def test_cli_labels_estimates(self):
        out = run_cli("odds", "--target", "fire_res", "--prices", DAY3, "--top", "40")
        self.assertRegex(out, r"Collarbone \(suffix\).*estimate")
        self.assertIn("Based on estimates, not game data", out)
        self.assertIn("estimate well_split (likely)", out)

        full = "+120 to maximum Life; +165 to maximum Mana; +203 to Evasion Rating"
        out = run_cli("odds", "--mods", full, "--rarity", "rare", "--ilvl", "64", "--target", "all_attr", "--prices", DAY3)
        self.assertIn("mod data", out)

        out = run_cli("solve", os.path.join(ROOT, "targets", "attack_ring_day3.json"), "--rollouts", "200")
        self.assertIn("V* (estimate)", out)
        self.assertIn("estimate catalyst_weight (likely)", out)

    def test_every_command_prints_its_help(self):
        for command in ("run", "compare", "trace", "odds", "sweetspot", "solve", "sensitivity", "value",
                        "fetch-prices", "fetch-coe2", "ingest-slot", "markov", "stops"):
            with self.subTest(command), self.assertRaises(SystemExit) as stop, redirect_stdout(io.StringIO()):
                cli_main([command, "--help"])
            self.assertEqual(stop.exception.code, 0)


class CorruptedAndFracturedTests(RingPoolTestCase):
    def test_corrupted_items_refuse_alchemy_catalysts_and_divines(self):
        crafter = Crafter({}, self.pool, None, self.prices)
        for op, step, rarity in (
            (crafter.op_alchemy, {}, "normal"),
            (crafter.op_catalyst, {"name": "Flesh Catalyst"}, "rare"),
            (crafter.op_divine, {}, "rare"),
        ):
            it = Item("Gold Ring", 82, self.pool)
            it.rarity, it.corrupted = rarity, True
            if rarity == "rare":
                it.mods = [Mod("life", "prefix", 1, 54, 120, "+# to maximum Life", lo=120, hi=139)]
            self.assertFalse(op(it, step))
            self.assertEqual((it.rarity, it.quality, it.cost, [m.value for m in it.mods]), (rarity, 0.0, 0.0, [120] * len(it.mods)))

    def test_divine_orb_leaves_fractured_mods_alone(self):
        crafter = Crafter({}, self.pool, None, self.prices, rng=random.Random(4))
        it = Item("Gold Ring", 82, self.pool)
        it.rarity = "rare"
        it.mods = [Mod("life", "prefix", 1, 54, 0, "+# to maximum Life", lo=1, hi=1000, fractured=True),
                   Mod("mana", "prefix", 1, 75, 0, "+# to maximum Mana", lo=1, hi=1000)]
        self.assertTrue(crafter.op_divine(it, {}))
        self.assertEqual(it.mods[0].value, 0)
        self.assertGreater(it.mods[1].value, 0)
        it.mods.pop()
        self.assertFalse(crafter.op_divine(it, {}))

    def test_divine_orb_rerolls_identity_selecting_mods_like_mageblood(self):
        legacies = (
            "Legacy of Amethyst", "Legacy of Basalt", "Legacy of Bismuth",
            "Legacy of Diamond", "Legacy of Gold", "Legacy of Granite",
            "Legacy of Jade", "Legacy of Quicksilver", "Legacy of Ruby",
            "Legacy of Sapphire", "Legacy of Silver", "Legacy of Stibnite",
            "Legacy of Sulphur", "Legacy of Topaz",
        )
        crafter = Crafter({}, self.pool, None, self.prices, rng=random.Random(7))
        it = Item("Utility Belt", 82, self.pool)
        it.rarity = "unique"
        it.mods = [
            Mod("Legacy of Gold", "explicit", 1, 1, 5, "Legacy of Gold", lo=1, hi=14, identity_pool=legacies),
            Mod("Legacy of Gold", "explicit", 1, 1, 5, "Legacy of Gold", lo=1, hi=14, identity_pool=legacies),
            Mod("Legacy of Bismuth", "explicit", 1, 1, 3, "Legacy of Bismuth", lo=1, hi=14, identity_pool=legacies),
            Mod("Legacy of Basalt", "explicit", 1, 1, 2, "Legacy of Basalt", lo=1, hi=14, identity_pool=legacies),
            Mod("mageblood_effect", "explicit", 1, 1, 39, "All Mage's Legacies have #% increased effect", lo=25, hi=50),
        ]
        before = [m.family for m in it.mods[:4]]
        self.assertTrue(crafter.op_divine(it, {}))
        after = [m.family for m in it.mods[:4]]
        self.assertNotEqual(after, before, "Divine Orb must reroll rollable identity-selecting Legacy mods")
        for m in it.mods[:4]:
            self.assertIn(m.family, legacies)
            self.assertEqual(m.text, m.family)
        self.assertTrue(25 <= it.mods[4].value <= 50)

        # Fractured identity-selecting mod (e.g. revealed Bloodmark) MUST stay locked on Divine.
        it_frac = Item("Utility Belt", 82, self.pool)
        it_frac.rarity = "rare"
        it_frac.mods = [
            Mod("Legacy of Gold", "suffix", 1, 1, 5, "Legacy of Gold", lo=1, hi=14, fractured=True, identity_pool=legacies),
            Mod("life", "prefix", 1, 54, 50, "+# to maximum Life", lo=1, hi=1000),
        ]
        self.assertTrue(crafter.op_divine(it_frac, {}))
        self.assertEqual(it_frac.mods[0].family, "Legacy of Gold")
        self.assertNotEqual(it_frac.mods[1].value, 50)


if __name__ == "__main__":
    unittest.main()
