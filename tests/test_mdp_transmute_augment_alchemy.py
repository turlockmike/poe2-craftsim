"""Tests for Normal -> Transmute -> Augment -> (miss: Orb of Alchemy) and Magic -> Orb of Alchemy in MDP."""
from __future__ import annotations

import time
import unittest

import _bootstrap  # noqa: F401
from poe2_craftsim.exact import solve_mdp
from poe2_craftsim.mdp import _CraftProblem, _make_representative_item, _Recovery
from poe2_craftsim.mdp_alchemy import alchemy_actions, transmute_actions
from poe2_craftsim.model import Item, Pool
from support import RingPoolTestCase


def _sapphire_jewel_pool() -> Pool:
    """Synthetic Sapphire Jewel pool (`max_p=2, max_s=2`, all mods `ilvl=1`, non-uniform weights)."""
    return Pool({
        "prefixes": [
            {"family": "es_inc", "text": "#% increased maximum Energy Shield", "tags": ["defences"], "tiers": [[1, 1, 10, 15, 500]]},
            {"family": "mana_inc", "text": "#% increased maximum Mana", "tags": ["mana"], "tiers": [[1, 1, 6, 10, 1000]]},
            {"family": "spell_dmg", "text": "#% increased Spell Damage", "tags": ["caster"], "tiers": [[1, 1, 10, 15, 1000]]},
            {"family": "cold_dmg", "text": "#% increased Cold Damage", "tags": ["cold"], "tiers": [[1, 1, 10, 15, 1200]]},
            {"family": "minion_dmg", "text": "Minions deal #% increased Damage", "tags": ["minion"], "tiers": [[1, 1, 10, 15, 600]]},
            {"family": "freeze_buildup", "text": "#% increased Freeze Buildup", "tags": ["cold"], "tiers": [[1, 1, 10, 15, 1500]]},
            {"family": "es_recharge", "text": "#% faster start of Energy Shield Recharge", "tags": ["defences"], "tiers": [[1, 1, 8, 12, 1200]]},
        ],
        "suffixes": [
            {"family": "minion_atk_spd", "text": "Minions have #% increased Attack and Cast Speed", "tags": ["minion"], "tiers": [[1, 1, 4, 8, 500]]},
            {"family": "crit_chance", "text": "#% increased Critical Hit Chance", "tags": ["critical"], "tiers": [[1, 1, 10, 15, 1000]]},
            {"family": "cast_spd", "text": "#% increased Cast Speed", "tags": ["caster"], "tiers": [[1, 1, 3, 5, 1000]]},
            {"family": "int_flat", "text": "+# to Intelligence", "tags": ["attribute"], "tiers": [[1, 1, 6, 12, 1500]]},
            {"family": "cold_res", "text": "+#% to Cold Resistance", "tags": ["cold"], "tiers": [[1, 1, 8, 12, 1200]]},
            {"family": "chill_dur", "text": "#% increased Chill Duration", "tags": ["cold"], "tiers": [[1, 1, 10, 15, 1500]]},
            {"family": "mana_regen", "text": "#% increased Mana Regeneration Rate", "tags": ["mana"], "tiers": [[1, 1, 8, 12, 1300]]},
        ],
        "desecrated": {"desecrated": {"prefix": [], "suffix": []}},
        "bases": {"Sapphire Jewel": {"max_prefix": 2, "max_suffix": 2, "max_quality": 20}},
    })


def _brute_force_side_draws(
    entries: list[tuple[frozenset[str], list[tuple[int, float]]]],
    draws: int,
) -> dict[tuple[int, int], float]:
    """Direct brute-force ordered without-replacement enumeration for independent ground-truth checking."""
    out: dict[tuple[int, int], float] = {}

    def rec(step: int, hit_mask: int, junk: int, used: frozenset[str], prob: float) -> None:
        if step == draws:
            out[(hit_mask, junk)] = out.get((hit_mask, junk), 0.0) + prob
            return
        elig = [(g, outs, sum(w for _, w in outs)) for g, outs in entries if g.isdisjoint(used)]
        rem_w = sum(tw for _, _, tw in elig)
        if rem_w <= 0.0:
            out[(hit_mask, junk)] = out.get((hit_mask, junk), 0.0) + prob
            return
        for g, outs, _ in elig:
            next_used = used | g
            for mm, w in outs:
                needed = mm & ~hit_mask
                if needed:
                    nm, nj = hit_mask | (needed & -needed), junk
                else:
                    nm, nj = hit_mask, junk + 1
                rec(step + 1, nm, nj, next_used, prob * (w / rem_w))

    rec(0, 0, 0, frozenset(), 1.0)
    return out


class NormalTransmuteAugmentAlchemyMdpTests(RingPoolTestCase):
    def _jewel_spec(self, targets: list[dict], base_cost: float = 12.0) -> dict:
        return {
            "name": "Normal Sapphire Jewel Craft",
            "base": "Sapphire Jewel",
            "ilvl": 82,
            "base_cost": base_cost,
            "start_rarity": "normal",
            "targets": targets,
            "allow_essences": [],
            "allow_catalysts": False,
            "allow_desecrate": False,
            "allow_annul": False,
            "allow_omen_of_light": False,
        }

    def _jewel_prices(self, **overrides: float) -> dict[str, float]:
        prices = {
            "Divine Orb": 120.0,
            "Orb of Transmutation": 0.05,
            "Orb of Augmentation": 0.05,
            "Greater Orb of Augmentation": 5.0,
            "Orb of Alchemy": 2.0,
            "Regal Orb": 1.0,
            "Perfect Regal Orb": 25.0,
            "Exalted Orb": 1.0,
            "Greater Exalted Orb": 8.0,
            "Perfect Exalted Orb": 80.0,
            "Omen of Sinistral Exaltation": 15.0,
            "Omen of Dextral Exaltation": 15.0,
            "Omen of Sinistral Alchemy": 5.0,
            "Omen of Dextral Alchemy": 5.0,
        }
        prices.update(overrides)
        return prices

    def test_normal_sapphire_jewel_chooses_transmute_augment_then_alchemy_on_miss(self):
        """Normal Sapphire Jewel (2P/2S, all ilvl=1): Transmute -> Augment -> (2 dead Magic: Orb of Alchemy)."""
        pool = _sapphire_jewel_pool()
        targets = [
            {"label": "Max ES", "side": "prefix", "families": ["es_inc"], "max_tier": 1},
            {"label": "Minion Speed", "side": "suffix", "families": ["minion_atk_spd"], "max_tier": 1},
        ]
        spec = self._jewel_spec(targets, base_cost=15.0)
        prices = self._jewel_prices()
        recovery = _Recovery.from_spec(spec, None, None, None, None)
        problem = _CraftProblem(spec, pool, prices, recovery)

        # 1. Start state is Normal (0, 0, 0, 0, 0) and describes cleanly
        self.assertEqual(problem.start, (0, 0, 0, 0, 0))
        self.assertEqual(problem.describe(problem.start), "Normal | 0 hits | clean")
        self.assertEqual((problem.max_p, problem.max_s), (2, 2))

        # 2. Normal state emits Orb of Transmutation and Orb of Alchemy, NOT useless Alchemy omens or unpriced Greater/Perfect Transmute
        normal_actions = problem.actions(problem.start)
        normal_names = [name for name, _, _ in normal_actions]
        self.assertIn("Orb of Transmutation", normal_names)
        self.assertIn("Orb of Alchemy", normal_names)
        self.assertNotIn("Greater Orb of Transmutation", normal_names)
        self.assertNotIn("Perfect Orb of Transmutation", normal_names)
        self.assertFalse(any("Sinistral Alchemy" in n or "Dextral Alchemy" in n for n in normal_names))

        # 3. Magic 2-dead-mod state (1, 0, 1, 1, 0) emits Orb of Alchemy (and NEVER Sinistral/Dextral Alchemy on 2P/2S)
        dead_magic = (1, 0, 1, 1, 0)
        dead_magic_actions = problem.actions(dead_magic)
        dead_names = [name for name, _, _ in dead_magic_actions]
        self.assertIn("Orb of Alchemy", dead_names)
        self.assertFalse(any("Sinistral Alchemy" in n or "Dextral Alchemy" in n for n in dead_names))

        # 4. Every Alchemy transition distribution sums to 1.0 and lands on exact 2P+2S Rare states
        for _name, _cost, trans in [a for a in normal_actions + dead_magic_actions if "Alchemy" in a[0]]:
            self.assertAlmostEqual(sum(p for _, p in trans), 1.0, places=12)
            for nxt, p in trans:
                self.assertGreater(p, 0.0)
                self.assertEqual(nxt[0], 2)
                hp, hs = problem.hit_counts(nxt[1])
                self.assertEqual(hp + nxt[2], 2)
                self.assertEqual(hs + nxt[3], 2)
                self.assertEqual(nxt[4], 0)

        # 5. Full solve_mdp chooses Transmute -> Augment -> (2 dead Magic: Orb of Alchemy) and beats Alchemy-only!
        res = solve_mdp(spec, pool, prices, mc_rollouts=4000, seed=42)
        by_state = {row["state"]: row for row in res["policy"]}
        self.assertEqual(by_state["Normal | 0 hits | clean"]["action"], "Orb of Transmutation")
        self.assertEqual(by_state["Magic | 0 hits | junk 1P/0S"]["action"], "Orb of Augmentation")
        self.assertEqual(by_state["Magic | 0 hits | junk 0P/1S"]["action"], "Orb of Augmentation")
        self.assertEqual(by_state["Magic | 0 hits | junk 1P/1S"]["action"], "Orb of Alchemy")

        # Compare against forcing Alchemy-only (making Transmute prohibitively expensive)
        alc_only_prices = self._jewel_prices(**{"Orb of Transmutation": 1000.0})
        res_alc_only = solve_mdp(spec, pool, alc_only_prices, mc_rollouts=0)
        alc_only_by_state = {row["state"]: row for row in res_alc_only["policy"]}
        self.assertEqual(alc_only_by_state["Normal | 0 hits | clean"]["action"], "Orb of Alchemy")
        self.assertLess(res["expected_cost_ex"], res_alc_only["expected_cost_ex"])

        # Rollout mean matches analytical V*
        rel_err = abs(res["mc_mean_ex"] - res["expected_cost_ex"]) / res["expected_cost_ex"]
        self.assertLess(rel_err, 0.06)

    def test_normal_sapphire_jewel_single_target(self):
        """1-target Normal Sapphire Jewel finishes immediately on Transmute/Augment/Alchemy hits."""
        pool = _sapphire_jewel_pool()
        spec = self._jewel_spec(
            [{"label": "Max ES", "side": "prefix", "families": ["es_inc"], "max_tier": 1}],
            base_cost=10.0,
        )
        res = solve_mdp(spec, pool, self._jewel_prices(), mc_rollouts=3000, seed=7)
        by_state = {row["state"]: row for row in res["policy"]}
        self.assertEqual(by_state["Normal | 0 hits | clean"]["action"], "Orb of Transmutation")
        self.assertEqual(by_state["Magic | 0 hits | junk 0P/1S"]["action"], "Orb of Augmentation")
        self.assertEqual(by_state["Magic | 0 hits | junk 1P/0S"]["action"], "Orb of Alchemy")
        self.assertEqual(by_state["Magic | 0 hits | junk 1P/1S"]["action"], "Orb of Alchemy")
        rel_err = abs(res["mc_mean_ex"] - res["expected_cost_ex"]) / res["expected_cost_ex"]
        self.assertLess(rel_err, 0.06)

    def test_3p3s_ring_alchemy_and_sinistral_dextral_omens_and_transmute_grades(self):
        """On 3P/3S Gold Ring: plain Alchemy is 2P/2S, Sinistral/Dextral Alchemy emit ONLY when priced (3P/1S, 1P/3S),
        and Greater/Perfect Transmutation emit when ilvl >= 44/70 changes the multi-tier pool."""
        spec = {
            "name": "Normal Gold Ring",
            "base": "Gold Ring",
            "ilvl": 82,
            "base_cost": 20.0,
            "start_rarity": "normal",
            "targets": [
                {"label": "T1-2 Flat Ltng", "side": "prefix", "families": ["ltng_att"], "max_tier": 2},
                {"label": "T1-2 Fire Res", "side": "suffix", "families": ["fire_res"], "max_tier": 2},
            ],
            "allow_essences": [],
            "allow_catalysts": False,
            "allow_desecrate": False,
            "allow_annul": False,
            "allow_omen_of_light": False,
        }
        # Without Alchemy omens priced: only plain Alchemy is emitted
        base_prices = {**self.prices, "Orb of Alchemy": 1.0}
        rec = _Recovery.from_spec(spec, None, None, None, None)
        prob_no_omen = _CraftProblem(spec, self.pool, base_prices, rec)
        norm_acts = prob_no_omen.actions(prob_no_omen.start)
        norm_names = [n for n, _, _ in norm_acts]
        self.assertIn("Orb of Transmutation", norm_names)
        self.assertIn("Greater Orb of Transmutation", norm_names)
        self.assertIn("Perfect Orb of Transmutation", norm_names)
        self.assertIn("Orb of Alchemy", norm_names)
        self.assertNotIn("Orb of Alchemy + Sinistral Alchemy", norm_names)
        self.assertNotIn("Orb of Alchemy + Dextral Alchemy", norm_names)

        # With Alchemy omens priced: 2P/2S plain, 3P/1S Sinistral, 1P/3S Dextral
        omen_prices = {
            **base_prices,
            "Omen of Sinistral Alchemy": 4.0,
            "Omen of Dextral Alchemy": 6.0,
        }
        prob_omen = _CraftProblem(spec, self.pool, omen_prices, rec)
        t0 = time.perf_counter()
        alc_acts = alchemy_actions(prob_omen, _make_representative_item("Gold Ring", 82, self.pool, prob_omen.targets, prob_omen.start), prob_omen.start)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(elapsed_ms, 50.0)

        by_name = {name: (cost, trans) for name, cost, trans in alc_acts}
        self.assertEqual(set(by_name), {"Orb of Alchemy", "Orb of Alchemy + Sinistral Alchemy", "Orb of Alchemy + Dextral Alchemy"})
        self.assertAlmostEqual(by_name["Orb of Alchemy + Sinistral Alchemy"][0], 5.0)
        self.assertAlmostEqual(by_name["Orb of Alchemy + Dextral Alchemy"][0], 7.0)

        for label, (exp_p, exp_s) in (
            ("Orb of Alchemy", (2, 2)),
            ("Orb of Alchemy + Sinistral Alchemy", (3, 1)),
            ("Orb of Alchemy + Dextral Alchemy", (1, 3)),
        ):
            trans = by_name[label][1]
            self.assertAlmostEqual(sum(p for _, p in trans), 1.0, places=12)
            for nxt, p in trans:
                self.assertGreater(p, 0.0)
                hp, hs = prob_omen.hit_counts(nxt[1])
                self.assertEqual((hp + nxt[2], hs + nxt[3]), (exp_p, exp_s))

        # Memoization hit returns identical transition list object on Magic state
        magic_state = (1, 0, 1, 1, 0)
        magic_rep = _make_representative_item("Gold Ring", 82, self.pool, prob_omen.targets, magic_state)
        alc_magic = {name: trans for name, _, trans in alchemy_actions(prob_omen, magic_rep, magic_state)}
        self.assertIs(alc_magic["Orb of Alchemy"], by_name["Orb of Alchemy"][1])

    def test_exact_alchemy_probabilities_match_brute_force_with_shared_groups_and_multi_tier(self):
        """Cross-check exact Alchemy DP against brute-force ordered enumeration (shared mod groups + multi-tier + 3P/1S)."""
        pool = Pool({
            "prefixes": [
                # Shared group G_GEM between target spell_lvl and junk melee_lvl; multi-tier target (T1 hit, T2 junk)
                {"family": "spell_lvl", "group": "G_GEM", "text": "+# Spell", "tags": ["caster"], "tiers": [[1, 1, 1, 1, 100], [2, 1, 1, 1, 200]]},
                {"family": "melee_lvl", "group": "G_GEM", "text": "+# Melee", "tags": ["attack"], "tiers": [[1, 1, 1, 1, 300]]},
                {"family": "life", "group": "G_LIFE", "text": "+# Life", "tags": ["life"], "tiers": [[1, 1, 50, 60, 400]]},
                {"family": "mana", "group": "G_MANA", "text": "+# Mana", "tags": ["mana"], "tiers": [[1, 1, 50, 60, 400]]},
                {"family": "evasion", "group": "G_EVA", "text": "+# Evasion", "tags": ["defences"], "tiers": [[1, 1, 50, 60, 700]]},
            ],
            "suffixes": [
                {"family": "fire_res", "group": "G_FR", "text": "+#% Fire", "tags": ["fire"], "tiers": [[1, 1, 30, 35, 250], [2, 1, 15, 20, 500]]},
                {"family": "cold_res", "group": "G_CR", "text": "+#% Cold", "tags": ["cold"], "tiers": [[1, 1, 30, 35, 350]]},
                {"family": "str_dex", "group": "G_STR|G_DEX", "text": "+# Str/Dex", "tags": ["attribute"], "tiers": [[1, 1, 10, 15, 200]]},
                {"family": "str_only", "group": "G_STR", "text": "+# Str", "tags": ["attribute"], "tiers": [[1, 1, 10, 15, 500]]},
                {"family": "int_only", "group": "G_INT", "text": "+# Int", "tags": ["attribute"], "tiers": [[1, 1, 10, 15, 500]]},
            ],
            "desecrated": {"desecrated": {"prefix": [], "suffix": []}},
            "bases": {"Gold Ring": {"max_prefix": 3, "max_suffix": 3, "max_quality": 20}},
        })
        spec = {
            "name": "Exact BF Check",
            "base": "Gold Ring",
            "ilvl": 82,
            "base_cost": 10.0,
            "start_rarity": "normal",
            "targets": [
                {"label": "T1 Spell", "side": "prefix", "families": ["spell_lvl"], "max_tier": 1},
                {"label": "Life", "side": "prefix", "families": ["life"], "max_tier": 1},
                {"label": "T1 Fire", "side": "suffix", "families": ["fire_res"], "max_tier": 1},
            ],
        }
        prices = {"Orb of Alchemy": 1.0, "Omen of Sinistral Alchemy": 2.0, "Omen of Dextral Alchemy": 2.0}
        rec = _Recovery.from_spec(spec, None, None, None, None)
        prob = _CraftProblem(spec, pool, prices, rec)
        rep = _make_representative_item("Gold Ring", 82, pool, prob.targets, prob.start)
        got_by_name = {n: dict(t) for n, _, t in alchemy_actions(prob, rep, prob.start)}

        p_entries = [
            (frozenset({"G_GEM"}), [(0b001, 100.0), (0, 500.0)]),
            (frozenset({"G_LIFE"}), [(0b010, 400.0)]),
            (frozenset({"G_MANA"}), [(0, 400.0)]),
            (frozenset({"G_EVA"}), [(0, 700.0)]),
        ]
        s_entries = [
            (frozenset({"G_FR"}), [(0b100, 250.0), (0, 500.0)]),
            (frozenset({"G_CR"}), [(0, 350.0)]),
            (frozenset({"G_STR", "G_DEX"}), [(0, 200.0)]),
            (frozenset({"G_STR"}), [(0, 500.0)]),
            (frozenset({"G_INT"}), [(0, 500.0)]),
        ]

        for label, (np, ns) in (
            ("Orb of Alchemy", (2, 2)),
            ("Orb of Alchemy + Sinistral Alchemy", (3, 1)),
            ("Orb of Alchemy + Dextral Alchemy", (1, 3)),
        ):
            bf_p = _brute_force_side_draws(p_entries, np)
            bf_s = _brute_force_side_draws(s_entries, ns)
            expected: dict[tuple[int, int, int, int, int], float] = {}
            for (mp, jp), pp in bf_p.items():
                for (ms, js), ps in bf_s.items():
                    st = (2, mp | ms, jp, js, 0)
                    expected[st] = expected.get(st, 0.0) + pp * ps
            got = got_by_name[label]
            self.assertAlmostEqual(sum(got.values()), 1.0, places=12)
            self.assertEqual(set(got), set(expected))
            for st, exp_p in expected.items():
                self.assertAlmostEqual(got[st], exp_p, places=12, msg=f"{label} mismatch at {st}")

    def test_corrupted_and_rare_guards(self):
        """Corrupted items and Rare items emit zero transmute/alchemy actions."""
        pool = _sapphire_jewel_pool()
        spec = self._jewel_spec(
            [{"label": "Max ES", "side": "prefix", "families": ["es_inc"], "max_tier": 1}],
            base_cost=10.0,
        )
        rec = _Recovery.from_spec(spec, None, None, None, None)
        prob = _CraftProblem(spec, pool, self._jewel_prices(), rec)

        corrupted_norm = Item("Sapphire Jewel", 82, pool)
        corrupted_norm.rarity = "normal"
        corrupted_norm.corrupted = True
        self.assertEqual(transmute_actions(prob, corrupted_norm, (0, 0, 0, 0, 0)), [])
        self.assertEqual(alchemy_actions(prob, corrupted_norm, (0, 0, 0, 0, 0)), [])

        corrupted_magic = Item("Sapphire Jewel", 82, pool)
        corrupted_magic.rarity = "magic"
        corrupted_magic.corrupted = True
        self.assertEqual(alchemy_actions(prob, corrupted_magic, (1, 0, 1, 1, 0)), [])

        rare_item = Item("Sapphire Jewel", 82, pool)
        rare_item.rarity = "rare"
        self.assertEqual(transmute_actions(prob, rare_item, (2, 0, 1, 1, 0)), [])
        self.assertEqual(alchemy_actions(prob, rare_item, (2, 0, 1, 1, 0)), [])


if __name__ == "__main__":
    unittest.main()
