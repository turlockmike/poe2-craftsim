"""Build crafting_golden_v2.json: more cases in the v1 format, for rules settled after v1 was published.

    python tests/golden/generate_crafting_golden_v2.py path/to/poe2db_1_0.json

New here: mods in two mod groups, Lord omens that leave exactly 3 mods, and currencies a Corrupted item refuses.
As in v1, every probability is worked out by hand and by brute force, and the library is never imported.
"""
from __future__ import annotations

import hashlib
import json
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent))
import generate_crafting_golden_v1 as v1  # noqa: E402

OUT = Path(__file__).with_name("crafting_golden_v2.json")
SLOTS = ("Ring", "Belt")
REMOVING_OMENS = {"Omen of Dextral Erasure": "suffix"}


# --- Brute force that knows about two-group mods -------------------------------
def groups(name: str) -> set[str]:
    return set(name.split("|"))


def p_draw(options: list[tuple[dict[str, Any], Fraction]], held: set[str], query: dict[str, Any], draws: int = 1) -> Fraction:
    """P(at least one match) in weighted draws that never share a group with `held` or with an earlier draw."""
    left = [(mod, w) for mod, w in options if not groups(mod["group"]) & held]
    total = sum(w for _, w in left)
    if not draws or not total:
        return Fraction(0)
    return sum(
        (w / total * (1 if v1.matches(mod, query) else p_draw(left, held | groups(mod["group"]), query, draws - 1)) for mod, w in left),
        Fraction(0),
    )


def brute_force(case: dict[str, Any], pool: dict[str, Any]) -> Fraction | bool:
    item, omens, query = case["item"], case["action"]["omens"], case.get("query")
    currency, mods = case["action"]["currency"], item["mods"]
    if item["corrupted"]:
        return False
    assert item["rarity"] == "rare" and not case["action"]["min_modifier_level"]
    held = set().union(*(groups(m["group"]) for m in mods))

    if currency == "Exalted Orb":
        side = next(v1.SIDE_OMENS[o] for o in omens)
        return p_draw(v1.rollable(pool, side, item["item_level"], 0, ()), held, query)
    if currency == "Chaos Orb":
        side = next(REMOVING_OMENS[o] for o in omens)
        assert len(mods) == 6
        removable = [m for m in mods if m["side"] == side]
        options = v1.rollable(pool, side, item["item_level"], 0, ())
        kept = [set().union(*(groups(m["group"]) for m in mods if m is not gone)) for gone in removable]
        return sum((p_draw(options, k, query) for k in kept), Fraction(0)) / len(removable)
    side = next(v1.SIDE_OMENS[o] for o in omens if o in v1.SIDE_OMENS)
    lord = next(v1.LORD_OMENS[o] for o in omens if o in v1.LORD_OMENS)
    options = [
        ({"side": side, "group": d["family"], "ilvl": d["ilvl"], "text": d["str"]}, Fraction(d["weight"]))
        for d in pool[f"desecrated_{side}"] if lord in d["lord"] and not groups(d["family"]) & held
    ]
    assert len(options) == 3, "with any other number the answer depends on weights or on a rule nobody has tested"
    return p_draw(options, set(), query, 3)


class Builder(v1.Builder):
    brute_force = staticmethod(brute_force)


# --- The cases -------------------------------------------------------------------
def build(pools: dict[str, Any]) -> list[dict[str, Any]]:
    b = Builder(pools)
    life, mana = ("prefix", "IncreasedLife", 54), ("prefix", "IncreasedMana", 75)
    evasion = ("prefix", "IncreasedEvasionRating", 70)
    fire, cold = ("suffix", "FireResistance", 82), ("suffix", "ColdResistance", 71)
    str_dex = ("suffix", "Strength|Dexterity", 65, {"desecrated": True})
    dex = "Omen of Dextral Exaltation"

    # Mods in two groups. Ring suffixes weigh 91950 at item level 82; each attribute and each resistance weighs 8000.
    two = "A mod listed under two groups, joined by '|', is in both: it excludes every mod in either group."
    source = ("poe2db.tw lists both groups. Among 20 listed rares with such a mod, none also had one of its two attributes, "
              "while one had the third.")
    b.add("two_groups_block_the_first_group", "Ring", [life, str_dex], "Exalted Orb", [dex],
          event="adds", query={"groups": ["Strength"]}, arithmetic="0 / (91950 - 2 * 8000)", rule=two, source=source)
    b.add("two_groups_block_the_second_group", "Ring", [life, str_dex], "Exalted Orb", [dex],
          event="adds", query={"groups": ["Dexterity"]}, arithmetic="0 / (91950 - 2 * 8000)", rule=two, source=source)
    b.add("two_groups_leave_other_groups_alone", "Ring", [life, str_dex], "Exalted Orb", [dex],
          event="adds", query={"groups": ["Intelligence"]}, arithmetic="8000 / (91950 - 2 * 8000)",
          rule=two + " Intelligence is in neither, so it can still roll.", source=source)
    b.add("two_groups_shrink_the_pool_for_every_mod", "Ring", [life, str_dex], "Exalted Orb", [dex],
          event="adds", query={"groups": ["FireResistance"], "min_ilvl": 82}, arithmetic="1000 / (91950 - 2 * 8000)",
          rule=two, source=source)
    b.add("two_groups_come_back_when_the_mod_is_removed", "Ring", [life, mana, evasion, fire, cold, str_dex],
          "Chaos Orb", ["Omen of Dextral Erasure"],
          event="adds", query={"groups": ["Strength"]}, arithmetic="1 / 3 * 8000 / (91950 - 2 * 8000)",
          rule="Strength can roll only if the Chaos Orb removed the Strength and Dexterity mod, 1 of 3 suffixes.", source=source)

    # Lord omens with exactly 3 mods left, so all 3 are shown and their hidden weights do not matter.
    right, left = "Omen of Dextral Necromancy", "Omen of Sinistral Necromancy"
    bone, sovereign, shown = "Preserved Collarbone", "Omen of the Sovereign", "3 are left and the Well shows 3, so each is certain."
    b.add("well_held_attribute_blocks_a_two_group_mod", "Ring", [("suffix", "Strength", 74)], bone, [right, sovereign],
          event="offers", query={"groups": ["IncreasedSpeed"]}, arithmetic="1",
          rule="Ulaman has 4 ring suffixes; held Strength blocks the Strength and Dexterity one. " + shown, source=source)
    b.add("well_flask_regeneration_is_not_life_regeneration", "Belt", [("suffix", "LifeRegeneration", 68)], bone, [left, sovereign],
          base="Heavy Belt", event="offers", query={"groups": ["FlaskExtraLifeRegeneration"]}, arithmetic="1",
          rule="Ulaman has 3 belt prefixes; held Life Regeneration is another group and blocks none of them. " + shown,
          source="poe2db.tw mod groups")

    # Corrupted items.
    refused = "A Corrupted item cannot be changed by "
    text = "Game text on the Corrupted property"
    b.add("alchemy_corrupted_is_illegal", "Ring", [], "Orb of Alchemy", rarity="normal", corrupted=True, legal=False,
          rule=refused + "an Orb of Alchemy.", source=text)
    b.add("catalyst_corrupted_is_illegal", "Ring", [life, fire], "Flesh Catalyst", corrupted=True, legal=False,
          rule=refused + "a Catalyst.", source=text)
    b.add("divine_corrupted_is_illegal", "Ring", [life, fire], "Divine Orb", corrupted=True, legal=False,
          rule=refused + "a Divine Orb.", source=text)
    return b.cases


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    raw = Path(sys.argv[1]).read_bytes()
    data = json.loads(raw.decode("utf-8"))
    pools = {name: v1.trim_slot(data[name]) for name in SLOTS}
    doc = {
        "format": "poe2-crafting-golden",
        "version": 2,
        "game_version": "1.0.1",
        "source": {"file": "poe2db_1_0.json", "origin": "poe2db.tw ModsView export", "sha256": hashlib.sha256(raw).hexdigest()},
        "pools": {name: {"sha256": v1.pool_hash(pool), **pool} for name, pool in pools.items()},
        "cases": build(pools),
    }
    text = v1.render(doc)
    assert json.loads(text) == doc
    OUT.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {len(doc['cases'])} cases to {OUT.name}")


if __name__ == "__main__":
    main()
