"""Replays the shared golden crafting cases (tests/golden) through this library."""
import json
import random
import runpy
import unittest
from fractions import Fraction
from pathlib import Path

import _bootstrap  # noqa: F401
from poe2_craftsim.exact import exact_add_distribution, exact_desecrate_hit_prob, exact_double_exalt_hit_prob
from poe2_craftsim.model import CATALYST_TAG_MAP, CURRENCY_MIN_ILVL, Item, Mod, Pool
from poe2_craftsim.ops import Crafter
from poe2_craftsim.poe2db import _normalize_template, poe2db_slot_to_pool_dict
from poe2_craftsim.well import Well

GOLDEN = Path(__file__).parent / "golden"
SIDES = {"Sinistral": "prefix", "Dextral": "suffix"}
LORDS = {"Omen of the Sovereign": "ulaman", "Omen of the Liege": "amanamu", "Omen of the Blackblooded": "kurgal"}


class ScriptedRng(random.Random):
    """Follows a fixed list of picks and records how likely each one was."""

    def __init__(self, script):
        super().__init__(0)
        self.script, self.path = script, []

    def _pick(self, options, weights):
        i = len(self.path)
        n = self.script[i] if i < len(self.script) else 0
        self.path.append((n, len(options), weights[n] / sum(weights)))
        return options[n]

    def choice(self, seq):
        return self._pick(seq, [1] * len(seq))

    def choices(self, population, weights=None, *, cum_weights=None, k=1):
        assert k == 1 and cum_weights is None
        return [self._pick(population, weights or [1] * len(population))]

    def randint(self, a, b):
        return a


def every_outcome(run):
    """Yield `(probability, run(rng))` for every sequence of random picks `run` can make."""
    script = []
    while True:
        rng = ScriptedRng(script)
        result = run(rng)
        p = 1.0
        for _, _, q in rng.path:
            p *= q
        yield p, result
        while rng.path and rng.path[-1][0] + 1 == rng.path[-1][1]:
            rng.path.pop()
        if not rng.path:
            return
        script = [n for n, _, _ in rng.path]
        script[-1] += 1


class GoldenReplay:
    """Replays one golden file; the test classes at the end name the file."""

    name: str
    odds_cases: int  # how many cases the closed-form functions can answer

    @classmethod
    def setUpClass(cls):
        cls.doc = json.loads((GOLDEN / f"{cls.name}.json").read_text(encoding="utf-8"))
        cls.raw = {name: {k: v for k, v in pool.items() if k != "sha256"} for name, pool in cls.doc["pools"].items()}
        cls.pools = {}
        for name, raw in cls.raw.items():
            pool = poe2db_slot_to_pool_dict(raw, name)
            if name == "Ring":
                pool["bases"] = {"Breach Ring": {"max_quality": 40}}
            cls.pools[name] = Pool(pool)

    # --- translate a case into this library's terms ---
    def family_row(self, slot, mod):
        """Find this library's family for a raw poe2db mod: same group, and same text once numbers are removed."""
        pool = self.pools[slot]
        if mod["desecrated"]:
            rows = [o for lord in pool.desecrated.values() for o in lord[mod["side"]]]
        else:
            rows = pool[mod["side"] + "es"]
        found = [
            r for r in rows
            if r["group"] == mod["group"] and _normalize_template(r["text"]) == _normalize_template(mod["text"])
        ]
        self.assertEqual(len(found), 1, mod)
        return found[0]

    def make_item(self, case):
        spec = case["item"]
        it = Item(spec["base"], spec["item_level"], self.pools[case["pool"]])
        it.rarity, it.corrupted = spec["rarity"], spec["corrupted"]
        if spec["quality"]:
            self.assertEqual(CATALYST_TAG_MAP[spec["quality"]["catalyst"]], spec["quality"]["tag"])
            it.quality, it.quality_tag = spec["quality"]["percent"], spec["quality"]["tag"]
            self.assertLessEqual(it.quality, it.max_quality)
        for m in spec["mods"]:
            row = self.family_row(case["pool"], m)
            tier = 0 if m["desecrated"] else next(t[0] for t in row["tiers"] if t[1] == m["ilvl"])
            it.mods.append(Mod(
                row["family"], m["side"], tier, m["ilvl"], 1, row["text"], row["tags"],
                fractured=m["fractured"], desecrated=m["desecrated"],
            ))
        return it

    def make_step(self, case):
        """Return `(operation name, step options)` for the case's currency and omens."""
        currency, omens = case["action"]["currency"], case["action"]["omens"]
        step = {"side": next((side for name, side in SIDES.items() for o in omens if name in o), None)}
        if currency.startswith(("Greater", "Perfect")):
            step["grade"] = currency.split()[0].lower()
        if currency.endswith("Exalted Orb"):
            step |= {"catalyse": "Omen of Catalysing Exaltation" in omens, "double": "Omen of Greater Exaltation" in omens}
            return "op_exalt", step
        if currency.endswith("Chaos Orb"):
            return "op_chaos", step | {"whittle": "Omen of Whittling" in omens}
        if currency == "Orb of Alchemy":
            return "op_alchemy", step
        if currency == "Divine Orb":
            return "op_divine", step
        if currency.endswith("Catalyst"):
            return "op_catalyst", step | {"name": currency}
        if currency == "Orb of Annulment":
            return "op_annul", step | {"desecrated_only": "Omen of Light" in omens}
        step |= {"bone": currency, "pool": next((LORDS[o] for o in omens if o in LORDS), None)}
        return "op_desecrate", step | {"echoes": int("Omen of Abyssal Echoes" in omens)}

    def apply(self, case, rng):
        it = self.make_item(case)
        before = list(it.mods)
        op, step = self.make_step(case)
        used = getattr(Crafter({}, it.pool, None, {}, rng=rng), op)(it, step)
        return used, before, it.mods

    def is_match(self, case, side, family, ilvl, text):
        query, pool = case["query"], self.pools[case["pool"]]
        rows = pool[side + "es"] + [o for lord in pool.desecrated.values() for o in lord[side]]
        group = next(r["group"] for r in rows if r["family"] == family)
        return bool({*group.split("|")} & {*query["groups"]}) and ilvl >= query.get("min_ilvl", 0) and query.get("text_contains", "") in text

    # --- tests ---
    def test_file_matches_its_own_generator_and_hashes(self):
        """The embedded pools still give every expected value, by hand and by brute force."""
        generator = runpy.run_path(str(GOLDEN / f"generate_{self.name}.py"))
        pool_hash = generator.get("pool_hash") or generator["v1"].pool_hash
        for name, raw in self.raw.items():
            self.assertEqual(pool_hash(raw), self.doc["pools"][name]["sha256"], name)
        self.assertEqual(generator["build"](self.raw), self.doc["cases"])
        self.assertEqual(len({c["id"] for c in self.doc["cases"]}), len(self.doc["cases"]))
        for case in self.doc["cases"]:
            if "probability" in case["expect"]:
                self.assertEqual(float(Fraction(case["expect"]["probability"])), case["expect"]["value"])

    def test_every_case_through_the_exact_odds(self):
        """Exalt and Well of Souls odds from the closed-form functions."""
        seen = 0
        for case in self.doc["cases"]:
            op, step = self.make_step(case)
            if "query" not in case or op not in ("op_exalt", "op_desecrate"):
                continue
            seen += 1
            it = self.make_item(case)

            def hit(e, case=case):
                return self.is_match(case, e["side"], e["family"], e["ilvl"], e["text"])

            if op == "op_exalt":
                kwargs = {
                    "side": step["side"], "grade": step.get("grade", "normal"),
                    "bias_tag": it.quality_tag if step["catalyse"] else None, "quality": it.quality,
                }
                if step["double"]:
                    p = exact_double_exalt_hit_prob(it, hit, **kwargs)
                else:
                    p = sum(d["prob"] for d in exact_add_distribution(it, **kwargs) if hit(d))
            else:
                floor = CURRENCY_MIN_ILVL["ancient_bone"] if step["bone"].startswith("Ancient") else 0
                self.assertEqual(floor, case["action"]["min_modifier_level"])
                well = Well(it, step["side"], step["pool"], floor)
                p = well.hit_prob(hit, step["echoes"])
                entries = it.desecrated_candidates(step["side"], poolname=step["pool"], min_ilvl=floor)
                self.assertAlmostEqual(exact_desecrate_hit_prob(entries, hit, k=3, echoes=step["echoes"]), p, places=12)
            with self.subTest(case["id"]):
                self.assertAlmostEqual(p, case["expect"]["value"], places=12)
        self.assertEqual(seen, self.odds_cases)

    def test_every_case_through_the_crafting_engine(self):
        """Run the real currency operation once per possible random outcome and add up the odds."""
        for case in self.doc["cases"]:
            with self.subTest(case["id"]):
                if "legal" in case["expect"]:
                    used, before, after = self.apply(case, random.Random(1))
                    self.assertEqual(used, case["expect"]["legal"])
                    self.assertEqual([id(m) for m in after], [id(m) for m in before])
                    continue
                if case["event"] == "offers":
                    continue  # the engine keeps one of the three offers; the exact-odds test covers these
                total = hits = 0.0
                for p, (used, before, after) in every_outcome(lambda rng, case=case: self.apply(case, rng)):
                    self.assertTrue(used)
                    old, new = {id(m) for m in before}, {id(m) for m in after}
                    changed = [m for m in after if id(m) not in old] if case["event"] == "adds" else [
                        m for m in before if id(m) not in new
                    ]
                    total += p
                    hits += p * any(self.is_match(case, m.side, m.family, m.ilvl, m.text) for m in changed)
                self.assertAlmostEqual(total, 1.0, places=9)
                self.assertAlmostEqual(hits, case["expect"]["value"], places=9)


class GoldenV1Tests(GoldenReplay, unittest.TestCase):
    name = "crafting_golden_v1"
    odds_cases = 22


class GoldenV2Tests(GoldenReplay, unittest.TestCase):
    name = "crafting_golden_v2"
    odds_cases = 6


if __name__ == "__main__":
    unittest.main()
