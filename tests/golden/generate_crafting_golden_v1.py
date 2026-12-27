"""Build crafting_golden_v1.json from raw poe2db mod data, without using poe2_craftsim.

    python tests/golden/generate_crafting_golden_v1.py path/to/poe2db_1_0.json

Every expected probability is worked out twice, with exact fractions:
  1. by hand, as the `arithmetic` string in the case (family weights added up from the mod tables);
  2. by brute force, walking every possible draw over the raw tiers in this file.
The script stops if the two disagree. It never imports the library it is meant to check.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any

OUT = Path(__file__).with_name("crafting_golden_v1.json")
SLOTS = ("Ring", "Amulet", "Boots (INT)", "Quiver")

MECHANICS = "https://github.com/turlockmike/poe2-ledger docs/POE2_1_0_CRAFTING_MECHANICS.md"
CATALYST_FORMULA = "Craft of Exile 2, Omen of Catalysing Exaltation weight multiplier"

# Lowest modifier level each currency can add. 0 means no floor.
FLOORS = {"Greater Exalted Orb": 35, "Perfect Exalted Orb": 50, "Perfect Chaos Orb": 50, "Ancient Collarbone": 40}
SIDE_OMENS = {
    "Omen of Sinistral Exaltation": "prefix", "Omen of Dextral Exaltation": "suffix",
    "Omen of Sinistral Necromancy": "prefix", "Omen of Dextral Necromancy": "suffix",
    "Omen of Sinistral Erasure": "prefix", "Omen of Dextral Erasure": "suffix",
    "Omen of Sinistral Annulment": "prefix", "Omen of Dextral Annulment": "suffix",
}
LORD_OMENS = {"Omen of the Sovereign": "Ulaman", "Omen of the Liege": "Amanamu", "Omen of the Blackblooded": "Kurgal"}


# --- Raw mod data ------------------------------------------------------------
def trim_slot(slot: dict[str, Any]) -> dict[str, Any]:
    """Keep only the fields that decide odds, in the same layout as poe2db_1_0.json."""
    out: dict[str, Any] = {}
    for side in ("prefix", "suffix"):
        out[side] = [
            {
                "family": fam["family"],
                "tags": fam["tags"],
                "tiers": [{k: t[k] for k in ("ilvl", "weight", "str", "tags") if k in t} for t in fam["tiers"]],
            }
            for fam in slot[side]
        ]
        out[f"desecrated_{side}"] = [
            {k: d[k] for k in ("ilvl", "weight", "weight_known", "lord", "tags", "str", "family")}
            for d in slot[f"desecrated_{side}"]
        ]
    return out


def pool_hash(pool: dict[str, Any]) -> str:
    """SHA-256 of the pool as compact JSON with sorted keys, UTF-8, no ASCII escaping."""
    text = json.dumps(pool, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# --- Independent brute force ---------------------------------------------------
def multiplier(quality: int) -> Fraction:
    return 1 + Fraction(min(quality, 20), 5) + Fraction(12 * max(quality - 20, 0), 100)


def rollable(pool, side, ilvl, floor, held, tag=None, mult=Fraction(1)):
    """Every tier the item can gain on `side`, as (tier row, weight)."""
    out = []
    for fam in pool[side]:
        if fam["family"] in held:
            continue
        tiers = [t for t in fam["tiers"] if t["ilvl"] <= ilvl]
        above = [t for t in tiers if t["ilvl"] >= floor]
        if tiers and not above:  # family retention
            best = max(t["ilvl"] for t in tiers)
            above = [t for t in tiers if t["ilvl"] == best]
        for t in above:
            weight = Fraction(t["weight"]) * (mult if tag and tag in t.get("tags", fam["tags"]) else 1)
            out.append(({"side": side, "group": fam["family"], "ilvl": t["ilvl"], "text": t["str"]}, weight))
    return out


def matches(mod, query):
    return (
        ("side" not in query or mod["side"] == query["side"])
        and ("groups" not in query or mod["group"] in query["groups"])
        and mod["ilvl"] >= query.get("min_ilvl", 0)
        and query.get("text_contains", "") in mod["text"]
    )


def p_any(options, draws, query):
    """P(at least one match) in `draws` weighted draws; each draw removes the drawn mod's whole group."""
    total = sum(w for _, w in options)
    if draws == 0 or total == 0:
        return Fraction(0)
    p = Fraction(0)
    misses: dict[str, Fraction] = {}
    for mod, w in options:
        if matches(mod, query):
            p += w / total
        else:
            misses[mod["group"]] = misses.get(mod["group"], Fraction(0)) + w / total
    if draws > 1:
        for group, w in misses.items():
            p += w * p_any([o for o in options if o[0]["group"] != group], draws - 1, query)
    return p


def brute_force(case, pool) -> Fraction | bool:
    item, action, query = case["item"], case["action"], case.get("query")
    currency, omens = action["currency"], action.get("omens", [])
    mods, ilvl = item["mods"], item["item_level"]
    floor = action["min_modifier_level"]
    held = {m["group"] for m in mods}
    on_side = {s: [m for m in mods if m["side"] == s] for s in ("prefix", "suffix")}
    side = next((SIDE_OMENS[o] for o in omens if o in SIDE_OMENS), None)
    legality = "legal" in case["expect"]

    if item["corrupted"] or item["rarity"] != "rare":
        return False
    if currency.endswith("Exalted Orb"):
        open_sides = [s for s in on_side if len(on_side[s]) < 3 and side in (None, s)]
        if legality or not open_sides:
            return bool(open_sides)
        assert len(open_sides) == 1, "which side a plain Exalt picks is not covered by this file"
        tag, mult = None, Fraction(1)
        if "Omen of Catalysing Exaltation" in omens:
            tag, mult = item["quality"]["tag"], multiplier(item["quality"]["percent"])
        draws = 2 if "Omen of Greater Exaltation" in omens else 1
        assert draws <= 3 - len(on_side[open_sides[0]])
        return p_any(rollable(pool, open_sides[0], ilvl, floor, held, tag, mult), draws, query)
    if currency.endswith("Collarbone") or currency.endswith("Jawbone"):
        if currency.startswith("Gnawed") and ilvl > 64 or ilvl < floor or any(m["desecrated"] for m in mods):
            return False
        if legality:
            return True
        assert side and len(on_side[side]) < 3
        lord = next((LORD_OMENS[o] for o in omens if o in LORD_OMENS), None)
        special = [d for d in pool[f"desecrated_{side}"] if d["ilvl"] <= ilvl and d["family"] not in held]
        if lord:
            options = [
                ({"side": side, "group": d["family"], "ilvl": d["ilvl"], "text": d["str"]}, Fraction(d["weight"]))
                for d in special if lord in d["lord"]
            ]
        else:
            assert not special, "the weights of Desecrated mods are unknown"
            options = rollable(pool, side, ilvl, floor, held)
        p = p_any(options, 3, query)
        return 1 - (1 - p) ** 2 if "Omen of Abyssal Echoes" in omens else p

    removable = [m for m in mods if not m["fractured"] and side in (None, m["side"])]
    if "Omen of Light" in omens:
        removable = [m for m in removable if m["desecrated"]]
    if "Omen of Whittling" in omens:
        lowest = min(m["ilvl"] for m in removable)
        removable = [m for m in removable if m["ilvl"] == lowest]
    if legality or not removable:
        return bool(removable)
    if case["event"] == "removes":
        return Fraction(sum(matches(m, query) for m in removable), len(removable))
    p = Fraction(0)
    for gone in removable:
        # Both sides are full in these cases, so the new mod can only land where the old one was.
        assert len(on_side["prefix"]) == len(on_side["suffix"]) == 3
        p += p_any(rollable(pool, gone["side"], ilvl, floor, held - {gone["group"]}), 1, query) / len(removable)
    return p


# --- Case helpers --------------------------------------------------------------
class Builder:
    brute_force = staticmethod(brute_force)  # the v2 generator has its own

    def __init__(self, pools: dict[str, Any]):
        self.pools = pools
        self.cases: list[dict[str, Any]] = []

    def mod(self, slot, side, group, ilvl, contains="", fractured=False, desecrated=False):
        if desecrated:
            rows = [(d["family"], d) for d in self.pools[slot][f"desecrated_{side}"]]
        else:
            rows = [(f["family"], t) for f in self.pools[slot][side] for t in f["tiers"]]
        found = [t for fam, t in rows if fam == group and t["ilvl"] == ilvl and contains in t["str"]]
        assert len(found) == 1, (slot, side, group, ilvl, len(found))
        return {
            "side": side, "group": group, "ilvl": ilvl, "text": found[0]["str"],
            "fractured": fractured, "desecrated": desecrated,
        }

    def add(self, id, slot, mods, currency, omens=(), *, rule, source, event=None, query=None, arithmetic=None,
            legal=None, ilvl=82, rarity="rare", corrupted=False, quality=None, base=None):
        base = base or {"Ring": "Gold Ring", "Amulet": "Solar Amulet", "Boots (INT)": "Silk Slippers", "Quiver": "Broadhead Quiver"}[slot]
        item = {
            "base": base, "rarity": rarity, "item_level": ilvl, "corrupted": corrupted, "quality": quality,
            "mods": [self.mod(slot, *m[:3], **(m[3] if len(m) > 3 else {})) for m in mods],
        }
        case: dict[str, Any] = {
            "id": id, "pool": slot, "item": item,
            "action": {"currency": currency, "omens": list(omens), "min_modifier_level": FLOORS.get(currency, 0)},
        }
        if legal is None:
            by_hand = sum_of(arithmetic)
            case |= {
                "event": event, "query": query,
                "expect": {"probability": str(by_hand), "value": float(by_hand)},
                "arithmetic": arithmetic,
            }
        else:
            by_hand = legal
            case["expect"] = {"legal": legal}
        case |= {"rule": rule, "source": source}
        got = self.brute_force(case, self.pools[slot])
        assert got == by_hand, f"{id}: by hand {by_hand}, brute force {got}"
        self.cases.append(case)


def sum_of(arithmetic: str) -> Fraction:
    """Evaluate `+ - * / **` arithmetic on whole numbers as exact fractions."""
    return Fraction(eval(re.sub(r"(?<!\*\* )\b\d+\b", lambda m: f"Fraction({m[0]})", arithmetic), {"Fraction": Fraction}))


# --- The cases -------------------------------------------------------------------
def build(pools: dict[str, Any]) -> list[dict[str, Any]]:
    b = Builder(pools)
    dex, sin = "Omen of Dextral Exaltation", "Omen of Sinistral Exaltation"
    life = ("prefix", "IncreasedLife", 54)
    mana = ("prefix", "IncreasedMana", 75)
    evasion = ("prefix", "IncreasedEvasionRating", 70)
    ele = ["FireResistance", "ColdResistance", "LightningResistance"]
    weights = "poe2db.tw mod weights"
    exalt_rule = "An Exalted Orb adds one mod; its chance is its weight over the weight of every mod that can still roll."
    group_rule = "An item never holds two mods from one mod group, so a held mod removes its whole group from the pool."

    # Exalted Orb with side omens. Ring at item level 82: suffixes weigh 91950, prefixes 75500.
    b.add("exalt_dextral_t1_fire_res", "Ring", [life], "Exalted Orb", [dex],
          event="adds", query={"groups": ["FireResistance"], "min_ilvl": 82},
          arithmetic="1000 / 91950", rule=exalt_rule + " Dextral limits it to suffixes.", source=weights)
    b.add("exalt_sinistral_t1_life", "Ring", [("suffix", "FireResistance", 82)], "Exalted Orb", [sin],
          event="adds", query={"groups": ["IncreasedLife"], "min_ilvl": 54},
          arithmetic="1000 / 75500", rule=exalt_rule + " Sinistral limits it to prefixes.", source=weights)
    b.add("exalt_full_prefixes_acts_like_dextral", "Ring", [life, mana, evasion], "Exalted Orb",
          event="adds", query={"groups": ["ChaosResistance"]},
          arithmetic="1500 / 91950", rule="With 3 of 3 prefixes filled, a plain Exalt can only add a suffix.", source=weights)
    b.add("exalt_dextral_greater_exaltation_all_res", "Ring", [life], "Exalted Orb", [dex, "Omen of Greater Exaltation"],
          event="adds", query={"groups": ["AllResistances"]},
          arithmetic=(
              "4000 / 91950"
              " + 6 * 8000 / 91950 * 4000 / 83950"        # Str, Dex, Int, Fire, Cold, Lightning
              " + 1600 / 91950 * 4000 / 90350"            # All Attributes
              " + 1500 / 91950 * 4000 / 90450"            # Chaos Resistance
              " + 5600 / 91950 * 4000 / 86350"            # Life Regeneration
              " + 6000 / 91950 * 4000 / 85950"            # Mana Regeneration
              " + 2 * 2000 / 91950 * 4000 / 89950"        # Life Leech, Mana Leech
              " + 2 * 4500 / 91950 * 4000 / 87450"        # Life and Mana per kill
              " + 2 * 3000 / 91950 * 4000 / 88950"        # Rarity, Light Radius
              " + 6250 / 91950 * 4000 / 85700"            # Cast Speed
          ),
          rule="Greater Exaltation adds two mods in turn; the first one's group cannot roll again for the second.", source=weights)
    b.add("exalt_full_item_is_illegal", "Ring",
          [life, mana, evasion, ("suffix", "FireResistance", 82), ("suffix", "ColdResistance", 82), ("suffix", "Strength", 74)],
          "Exalted Orb", legal=False, rule="An Exalted Orb needs an open prefix or suffix.", source=MECHANICS + " 1.2")
    b.add("exalt_dextral_full_suffixes_is_illegal", "Ring",
          [("suffix", "FireResistance", 82), ("suffix", "ColdResistance", 82), ("suffix", "Strength", 74)],
          "Exalted Orb", [dex], legal=False, rule="Dextral Exaltation needs an open suffix, even when prefixes are open.",
          source=MECHANICS + " 1.2")

    # Mod-group exclusion.
    b.add("group_held_resistance_leaves_the_pool", "Ring", [("suffix", "FireResistance", 1)], "Exalted Orb", [dex],
          event="adds", query={"groups": ele, "min_ilvl": 71},
          arithmetic="4 * 1000 / (91950 - 8000)", rule=group_rule, source=weights)
    skills = ("suffix", "IncreaseSocketedGemLevel")
    b.add("group_amulet_spell_skills_block_minion_skills", "Amulet", [(*skills, 10, {"contains": "all Spell Skills"})],
          "Exalted Orb", [dex], event="adds", query={"groups": [skills[1]], "text_contains": "all Minion Skills"},
          arithmetic="0 / (101500 - 5 * (100 + 250 + 500))",
          rule=group_rule + " All '+# to Level of all ... Skills' amulet mods are one group.", source=weights)
    b.add("group_amulet_skills_leave_the_pool_together", "Amulet", [(*skills, 10, {"contains": "all Spell Skills"})],
          "Exalted Orb", [dex], event="adds", query={"groups": ["AllResistances"], "min_ilvl": 80},
          arithmetic="800 / (101500 - 5 * (100 + 250 + 500))", rule=group_rule, source=weights)
    b.add("group_amulet_second_exalt_draw_respects_the_group", "Amulet", [("prefix", "IncreasedLife", 60)],
          "Exalted Orb", [dex, "Omen of Greater Exaltation"],
          event="adds", query={"groups": [skills[1]], "text_contains": "all Spell Skills"},
          arithmetic=(
              "850 / 101500"                              # first draw hits; the other 4 skill mods give no second chance
              " + 6 * 8000 / 101500 * 850 / 93500"       # Str, Dex, Int, Fire, Cold, Lightning
              " + 7200 / 101500 * 850 / 94300"           # All Attributes
              " + 4800 / 101500 * 850 / 96700"           # All Resistances
              " + 1500 / 101500 * 850 / 100000"           # Chaos Resistance
              " + 8000 / 101500 * 850 / 93500"           # Life Regeneration
              " + 2 * 6000 / 101500 * 850 / 95500"       # Mana Regeneration, Cast Speed
              " + 2 * 3875 / 101500 * 850 / 97625"       # Critical Hit Chance, Critical Damage
              " + 3000 / 101500 * 850 / 98500"           # Rarity
              " + 2 * 2500 / 101500 * 850 / 99000"       # Damage taken Recouped as Life, as Mana
          ),
          rule="If the first mod is another '+# to Level of all ... Skills' mod, the second cannot be one.", source=weights)
    b.add("group_boots_ailment_durations_exclude_each_other", "Boots (INT)",
          [("suffix", "ReducedAilmentDuration", 75, {"contains": "Shock"})], "Exalted Orb", [dex],
          event="adds", query={"groups": ["ReducedAilmentDuration"]},
          arithmetic="0 / 58050", rule=group_rule + " Reduced Shock, Chill and Freeze Duration are one group.", source=weights)

    # Item level and minimum modifier level.
    b.add("ilvl_81_cannot_roll_ilvl_82_tier", "Ring", [life], "Exalted Orb", [dex], ilvl=81,
          event="adds", query={"groups": ["FireResistance"], "min_ilvl": 82},
          arithmetic="0 / (91950 - 3 * 1000)", rule="A tier can only roll when its level is at most the item level.", source=weights)
    b.add("ilvl_68_all_res_top_tier", "Ring", [life], "Exalted Orb", [dex], ilvl=68,
          event="adds", query={"groups": ["AllResistances"], "min_ilvl": 68},
          # Gone at item level 68: Str/Dex/Int 74, three resistances 71 and 82, Chaos 81, Mana Regeneration 79.
          arithmetic="800 / (91950 - 3 * 1000 - 6 * 1000 - 250 - 1000)",
          rule="Lower item levels drop the higher tiers of other mods, which raises the odds of what is left.", source=weights)
    b.add("greater_exalt_floor_35_keeps_low_families", "Ring", [life], "Greater Exalted Orb", [dex],
          event="adds", query={"groups": ["AllResistances"], "min_ilvl": 54},
          arithmetic=(
              "2 * 800 / (3 * 4000"                       # Str, Dex, Int: levels 44 55 66 74
              " + 400"                                    # All Attributes: top level 33 is retained
              " + 3 * 5000"                               # Fire 36.., Cold 38.., Lightning 37..
              " + 3 * 800 + 4 * 250 + 2 * 800"            # All Res 40 54 68; Chaos 44 56 68 81; Life Regen 35 47
              " + 3 * 1000 + 2 * 1000 + 2 * 750 + 2 * 750"  # Mana Regen 42 55 79; both Leech 38; Life and Mana per kill
              " + 1000 + 1000 + 3 * 1250)"                # Rarity 40; Light Radius 30 is retained; Cast Speed 35 51 60
          ),
          rule="A Greater Exalt adds mods of level 35 or more; a family with none keeps its highest rollable tier.",
          source=MECHANICS + " 2")
    b.add("perfect_exalt_floor_50_keeps_rarity_prefix", "Ring", [("suffix", "FireResistance", 82)], "Perfect Exalted Orb", [sin],
          event="adds", query={"groups": ["ItemFoundRarityIncreasePrefix"], "min_ilvl": 47},
          arithmetic=(
              "1000 / (1000 + 5 * 1000 + 3 * 1000"        # Life 54; Mana 54 60 65 70 75; Evasion 54 65 70
              " + 1000 + 800 + 600 + 400"                 # Physical 54 60 65 75
              " + 3 * (500 + 400 + 300 + 200)"            # Fire, Cold, Lightning attack damage 54 60 65 75
              " + 800 + 400 + 1000"                       # Accuracy 58 67; Rarity 47 is retained
              " + 4 * 2 * 750)"                           # Fire, Cold, Lightning, Chaos % damage 65 75
          ),
          rule="A Perfect Exalt adds mods of level 50 or more; Rarity prefix tops out at 47 and is retained.",
          source=MECHANICS + " 2")

    # Catalyst weighting.
    catalysing = "Omen of Catalysing Exaltation"
    b.add("catalyst_20_fire_suffix", "Ring", [life], "Exalted Orb", [catalysing, dex],
          quality={"catalyst": "Xoph's Catalyst", "tag": "fire", "percent": 20},
          event="adds", query={"groups": ["FireResistance"], "min_ilvl": 71},
          arithmetic="2000 * 5 / (91950 + 4 * (8000 + 4000))",
          rule="Mods with the catalyst's tag weigh 1 + 0.2 per quality %, so 5x at 20%. All Resistances is also tagged fire.",
          source=CATALYST_FORMULA)
    b.add("catalyst_10_life_prefix", "Ring", [("suffix", "FireResistance", 82)], "Exalted Orb", [catalysing, sin],
          quality={"catalyst": "Flesh Catalyst", "tag": "life", "percent": 10},
          event="adds", query={"groups": ["IncreasedLife"], "min_ilvl": 46},
          arithmetic="2000 * 3 / (75500 + 2 * 8000)", rule="At 10% quality the multiplier is 1 + 0.2 * 10 = 3x.",
          source=CATALYST_FORMULA)
    b.add("catalyst_40_breach_ring_lightning", "Ring", [life], "Exalted Orb", [catalysing, dex], base="Breach Ring",
          quality={"catalyst": "Esh's Catalyst", "tag": "lightning", "percent": 40},
          event="adds", query={"groups": ["LightningResistance", "AllResistances"]},
          arithmetic="12000 * 37 / 5 / (91950 + 12000 * 32 / 5)",
          rule="Above 20% each quality % adds 0.12, so 40% on a Breach Ring gives 5 + 20 * 0.12 = 7.4x.", source=CATALYST_FORMULA)

    # Well of Souls. At item level 64 no Desecrated-only mod (all level 65) can appear, so every weight is known.
    # Ring prefixes then weigh: Life 8000, Mana 9000, Evasion 7000, Physical 6800, three elements 3400 each,
    # Accuracy 5600, Rarity 3000, four % damage 3000 each = 61600.
    bone, left, right = "Preserved Collarbone", "Omen of Sinistral Necromancy", "Omen of Dextral Necromancy"
    well_rule = "The Well offers 3 mods drawn by weight, one after another, never two from one group."
    b.add("well_ilvl_64_rarity_prefix", "Ring", [("suffix", "FireResistance", 60)], bone, [left], ilvl=64,
          event="offers", query={"groups": ["ItemFoundRarityIncreasePrefix"]},
          arithmetic=three_draws({"Life": 8000, "Mana": 9000, "Evasion": 7000, "Physical": 6800, "Fire": 3400, "Cold": 3400,
                                  "Lightning": 3400, "Accuracy": 5600, "Fire %": 3000, "Cold %": 3000, "Lightning %": 3000,
                                  "Chaos %": 3000}, 3000),
          rule=well_rule, source=MECHANICS + " 4.1; " + weights)
    b.add("well_ilvl_64_echoes_rerolls_once", "Ring", [("suffix", "FireResistance", 60)], bone, [left, "Omen of Abyssal Echoes"],
          ilvl=64, event="offers", query={"groups": ["ItemFoundRarityIncreasePrefix"]},
          arithmetic="1 - (1 - (" + three_draws({"Life": 8000, "Mana": 9000, "Evasion": 7000, "Physical": 6800, "Fire": 3400,
                                                 "Cold": 3400, "Lightning": 3400, "Accuracy": 5600, "Fire %": 3000,
                                                 "Cold %": 3000, "Lightning %": 3000, "Chaos %": 3000}, 3000) + ")) ** 2",
          rule="Abyssal Echoes lets you reroll all 3 offers once, so a miss needs two full misses.", source=MECHANICS + " 4.3")
    b.add("well_ancient_bone_floor_40", "Ring", [life, ("suffix", "FireResistance", 60)], "Ancient Collarbone", [right], ilvl=64,
          event="offers", query={"groups": ["ItemFoundRarityIncrease"]},
          arithmetic=three_draws({"Str": 2000, "Dex": 2000, "Int": 2000, "All Attributes": 400, "Cold": 2000, "Lightning": 2000,
                                  "All Res": 1600, "Chaos": 500, "Life Regen": 800, "Mana Regen": 2000, "Life Leech": 1000,
                                  "Mana Leech": 1000, "Life per kill": 1500, "Mana per kill": 1500, "Light Radius": 1000,
                                  "Cast Speed": 2500}, 1000),
          rule="An Ancient bone offers mods of level 40 or more; families with none keep their highest rollable tier.",
          source=MECHANICS + " 2")
    b.add("well_lord_with_exactly_3_mods_is_certain", "Ring", [("suffix", "FireResistance", 82)], bone, [left, "Omen of the Liege"],
          event="offers", query={"groups": ["IncreasedMinionDamageIfYouHitEnemy"]},
          arithmetic="1", rule="A Lord omen offers only that Lord's mods; Amanamu has 3 ring prefixes, so all 3 are shown.",
          source=MECHANICS + " 4.1")
    b.add("well_lord_with_1_mod_is_certain", "Quiver", [("suffix", "Dexterity", 74)], "Preserved Jawbone", [left, "Omen of the Sovereign"],
          event="offers", query={"groups": ["ProjectileDamage"], "text_contains": "Projectile Speed"},
          arithmetic="1", rule="A Lord with fewer than 3 mods for the slot always shows all of them; Ulaman has 1 quiver prefix.",
          source=MECHANICS + " 4.1")
    b.add("well_lord_held_group_leaves_3_of_4", "Ring", [("suffix", "LifeLeech", 38)], bone, [right, "Omen of the Liege"],
          event="offers", query={"groups": ["SkillEffectDuration"]},
          arithmetic="3 / 4",
          rule="Amanamu has 5 ring suffixes; the held Life Leech mod shares a group with one, leaving 4. "
               "The game hides these weights, so this case assumes they are equal.",
          source=MECHANICS + " 3 (weight_known: false)")
    b.add("well_ancient_bone_below_ilvl_40_is_illegal", "Ring", [("suffix", "FireResistance", 1)], "Ancient Collarbone", ilvl=39,
          legal=False, rule="Ancient bones need item level 40 or more.", source=MECHANICS + " 2")
    b.add("well_gnawed_bone_above_ilvl_64_is_illegal", "Ring", [("suffix", "FireResistance", 1)], "Gnawed Collarbone", ilvl=65,
          legal=False, rule="Gnawed bones need item level 64 or less.", source=MECHANICS + " 2")

    # Annulment.
    fire, cold, strength = (("suffix", g, i) for g, i in (("FireResistance", 82), ("ColdResistance", 71), ("Strength", 74)))
    annul = "Orb of Annulment"
    b.add("annul_skips_fractured_mods", "Ring", [life, mana, fire, cold, (*strength, {"fractured": True})], annul,
          event="removes", query={"groups": ["ColdResistance"]},
          arithmetic="1 / 4", rule="An Annulment removes one random mod; Fractured mods cannot be removed.", source=MECHANICS + " 1.9")
    b.add("annul_dextral_only_suffixes", "Ring", [life, mana, fire, cold, strength], annul, ["Omen of Dextral Annulment"],
          event="removes", query={"groups": ["ColdResistance"]},
          arithmetic="1 / 3", rule="Dextral Annulment removes a random suffix.", source="Omen of Dextral Annulment item text")
    b.add("annul_omen_of_light_only_desecrated", "Ring", [life, fire, ("suffix", "IncreasedSpeed", 65, {"desecrated": True})], annul,
          ["Omen of Light"], event="removes", query={"groups": ["IncreasedSpeed"]},
          arithmetic="1", rule="Omen of Light makes the Annulment remove the Desecrated mod.", source=MECHANICS + " 1.4")
    b.add("annul_corrupted_is_illegal", "Ring", [life, fire], annul, corrupted=True,
          legal=False, rule="A Corrupted item cannot be changed by an Orb of Annulment.",
          source="Game text on the Corrupted property")

    # Chaos and Whittling, on full rings so the new mod lands on the side that lost one.
    full = [life, mana, evasion, fire, cold, strength]
    b.add("chaos_dextral_erasure_all_res", "Ring", full, "Chaos Orb", ["Omen of Dextral Erasure"],
          event="adds", query={"groups": ["AllResistances"]},
          arithmetic="4000 / (91950 - 2 * 8000)",
          rule="Erasure removes a random suffix, then one mod is added; the two kept suffixes block their groups.", source=weights)
    b.add("chaos_can_return_the_removed_family", "Ring", full, "Chaos Orb",
          event="adds", query={"groups": ["FireResistance"]},
          arithmetic="1 / 6 * 8000 / (91950 - 2 * 8000)",
          rule="A Chaos Orb removes one of 6 mods; Fire Resistance can roll only if it was the one removed.", source=weights)
    b.add("whittling_removes_the_lowest_level_mod", "Ring", full, "Chaos Orb", ["Omen of Whittling"],
          event="removes", query={"groups": ["IncreasedLife"]},
          arithmetic="1", rule="Whittling removes the mod with the lowest level: Life 54, ahead of 70, 71, 74, 75 and 82.",
          source=MECHANICS + " 1.8")
    b.add("whittling_splits_ties", "Ring", [life, ("prefix", "PhysicalDamage", 54), mana, fire, cold, strength], "Chaos Orb",
          ["Omen of Whittling"], event="removes", query={"groups": ["IncreasedLife"]},
          arithmetic="1 / 2", rule="When two mods tie for the lowest level, each is equally likely to be removed.",
          source=MECHANICS + " 5.6")
    b.add("whittling_dextral_erasure_looks_at_suffixes_only", "Ring", full, "Perfect Chaos Orb",
          ["Omen of Whittling", "Omen of Dextral Erasure"], event="removes", query={"groups": ["ColdResistance"]},
          arithmetic="1", rule="With Dextral Erasure, Whittling removes the lowest-level suffix: Cold 71, not Life 54.",
          source=MECHANICS + " 4.3")
    b.add("whittling_skips_fractured_mods", "Ring", [(*life, {"fractured": True}), mana, evasion, fire, cold, strength], "Chaos Orb",
          ["Omen of Whittling"], event="removes", query={"groups": ["IncreasedEvasionRating"]},
          arithmetic="1", rule="A Fractured mod is never removed, so Whittling takes the next lowest: Evasion 70.",
          source=MECHANICS + " 1.9")
    return b.cases


def three_draws(others: dict[str, int], hit: int) -> str:
    """Write out P(hit in 3 draws) for one hit family among `others`: 1 - P(three misses in a row)."""
    total = sum(others.values()) + hit
    # Families with equal weight behave alike, so group them to keep the sum short.
    kinds: dict[int, int] = {}
    for w in others.values():
        kinds[w] = kinds.get(w, 0) + 1
    terms = []
    for w1, n1 in kinds.items():
        for w2, n2 in kinds.items():
            pairs = n1 * (n2 - (w1 == w2))
            if pairs:
                left = total - w1 - w2
                terms.append(f"{pairs} * {w1} / {total} * {w2} / {total - w1} * {left - hit} / {left}")
    return "1 - (" + " + ".join(terms) + ")"


def document(pools: dict[str, Any], source_sha256: str) -> dict[str, Any]:
    return {
        "format": "poe2-crafting-golden",
        "version": 1,
        "game_version": "1.0.1",
        "source": {"file": "poe2db_1_0.json", "origin": "poe2db.tw ModsView export", "sha256": source_sha256},
        "pools": {name: {"sha256": pool_hash(pool), **pool} for name, pool in pools.items()},
        "cases": build(pools),
    }


def render(doc: dict[str, Any]) -> str:
    """JSON with one mod family or one case field per line, so changes are easy to review."""
    def compact(x: Any) -> str:
        return json.dumps(x, ensure_ascii=False)

    def rows(items: list[Any], pad: str) -> str:
        return "[" + ",".join(f"\n{pad}  {compact(x)}" for x in items) + (f"\n{pad}]" if items else "]")

    lines = ["{"]
    lines += [f"  {compact(k)}: {compact(doc[k])}," for k in ("format", "version", "game_version", "source")]
    pools = [
        f"    {compact(name)}: {{\n" + ",\n".join(
            f"      {compact(k)}: {rows(v, '      ') if isinstance(v, list) else compact(v)}" for k, v in pool.items()
        ) + "\n    }"
        for name, pool in doc["pools"].items()
    ]
    lines.append('  "pools": {\n' + ",\n".join(pools) + "\n  },")
    cases = [
        "    {\n" + ",\n".join(f"      {compact(k)}: {compact(v)}" for k, v in case.items()) + "\n    }" for case in doc["cases"]
    ]
    lines.append('  "cases": [\n' + ",\n".join(cases) + "\n  ]")
    return "\n".join(lines) + "\n}\n"


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    raw = Path(sys.argv[1]).read_bytes()
    data = json.loads(raw.decode("utf-8"))
    pools = {name: trim_slot(data[name]) for name in SLOTS}
    doc = document(pools, hashlib.sha256(raw).hexdigest())
    text = render(doc)
    assert json.loads(text) == doc
    OUT.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {len(doc['cases'])} cases to {OUT.name}")


if __name__ == "__main__":
    main()
