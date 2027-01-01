"""Core PoE 2 (1.0.1) item, modifier pool, catalyst, and valuation model."""
from __future__ import annotations

import json
import math
import random
import re
from functools import lru_cache
from types import CodeType
from typing import Any

from .estimates import (
    CATALYST_BASE_QUALITY,
    CATALYST_DOUBLE_GAIN_CHANCE,
    CATALYST_GAIN_DECAY,
    CATALYST_GAIN_MAX,
    CATALYST_GAIN_OFFSET,
    CATALYST_GAIN_SCALE,
    CATALYST_RATE,
    CATALYST_RATE_ABOVE,
    HIDDEN_WEIGHT,
)

# Verified PoE 2 1.0 / 1.0.1 Minimum Modifier Level gates (poe2db / Craft of Exile 2).
# Note: Minimum Modifier Level NEVER removes a mod family from the pool (Family
# Retention): if no tier of a family meets the floor, the highest rollable tier
# of that family stays in the pool.
CURRENCY_MIN_ILVL: dict[str, int] = {
    "normal": 0,
    "greater": 35,          # Greater Regal / Exalt / Chaos / Forgemark
    "perfect": 50,          # Perfect Regal / Exalt / Chaos / Forgemark
    "greater_magic": 44,    # Greater Orb of Transmutation / Augmentation
    "perfect_magic": 70,    # Perfect Orb of Transmutation / Augmentation
    "greater_transmute": 44,
    "perfect_transmute": 70,
    "greater_augment": 44,
    "perfect_augment": 70,
    "ancient_bone": 40,     # Ancient Rib / Collarbone / Jawbone (requires item ilvl >= 40)
}

# Gnawed Rib / Collarbone / Jawbone can only be applied to items of item level <= 64.
GNAWED_BONE_MAX_ILVL: int = 64

# PoE 2 1.0.1 Forgemark slot eligibility, item-level bounds, and upgrade rules
# (verified against ConquerorsCurrencyTypes.datc64).
FORGEMARK_RULES: dict[str, dict[str, Any]] = {
    "Scarlet Hide": {
        "slots": frozenset({"body_armour", "helmet", "gloves", "boots", "shield", "focus", "buckler", "belt"}),
        "min_ilvl": 0,
        "max_ilvl": 64,
        "upgrading": False,
    },
    "Incurable Hide": {
        "slots": frozenset({"body_armour", "helmet", "gloves", "boots", "shield", "focus", "buckler", "belt"}),
        "min_ilvl": 35,
        "max_ilvl": 0,
        "upgrading": False,
    },
    "Undying Hide": {
        "slots": frozenset({"body_armour", "helmet", "gloves", "boots", "shield", "focus", "buckler", "belt"}),
        "min_ilvl": 50,
        "max_ilvl": 0,
        "upgrading": False,
    },
    "Sanguar Thread": {
        "slots": frozenset({"body_armour", "helmet", "gloves", "boots", "shield", "focus", "buckler", "belt"}),
        "min_ilvl": 0,
        "max_ilvl": 35,
        "upgrading": True,
    },
    "Vermilion Gold": {
        "slots": frozenset({"amulet", "ring", "belt"}),
        "min_ilvl": 0,
        "max_ilvl": 64,
        "upgrading": False,
    },
    "Auric Gold": {
        "slots": frozenset({"amulet", "ring", "belt"}),
        "min_ilvl": 35,
        "max_ilvl": 0,
        "upgrading": False,
    },
    "Eternal Gold": {
        "slots": frozenset({"amulet", "ring", "belt"}),
        "min_ilvl": 50,
        "max_ilvl": 0,
        "upgrading": False,
    },
    "Sanguar Oil": {
        "slots": frozenset({"amulet", "ring", "belt"}),
        "min_ilvl": 0,
        "max_ilvl": 35,
        "upgrading": True,
    },
    "Crimson Iron": {
        "slots": frozenset({"weapon", "quiver"}),
        "min_ilvl": 0,
        "max_ilvl": 64,
        "upgrading": False,
    },
    "Sanguine Iron": {
        "slots": frozenset({"weapon", "quiver"}),
        "min_ilvl": 35,
        "max_ilvl": 0,
        "upgrading": False,
    },
    "Sovereign Iron": {
        "slots": frozenset({"weapon", "quiver"}),
        "min_ilvl": 50,
        "max_ilvl": 0,
        "upgrading": False,
    },
    "Sanguar Resin": {
        "slots": frozenset({"weapon", "quiver"}),
        "min_ilvl": 0,
        "max_ilvl": 35,
        "upgrading": True,
    },
    "Raw Bloodstone": {
        "slots": frozenset({"jewel"}),
        "min_ilvl": 0,
        "max_ilvl": 0,
        "upgrading": False,
    },
}

# PoE 2 1.0.1 Bloodvial slot eligibility, item-level gates, and bloodmark tags
# (verified against ConquerorsCurrencyTypes.datc64 & Mods.datc64 Domain=30).
BLOODVIAL_RULES: dict[str, dict[str, Any]] = {
    "Bloodvial of Eldra": {
        "slots": frozenset({"helmet", "boots", "gloves", "body_armour", "shield", "focus", "buckler"}),
        "min_ilvl": 65,
        "bloodmark_tag": "conquerors_ezomyte_mod",
        "patch_note": "1.0.1 added Shield, Focus, and Buckler modifiers.",
    },
    "Bloodvial of Rithva": {
        "slots": frozenset({"amulet", "ring"}),
        "min_ilvl": 65,
        "bloodmark_tag": "conquerors_maraketh_mod",
    },
    "Bloodvial of Sevira": {
        "slots": frozenset({"amulet", "belt"}),
        "min_ilvl": 65,
        "drop_level": 75,
        "mod_ilvl": 65,
        "bloodmark_tag": "conquerors_vampire_mod",
    },
    "Bloodvial of Komaki": {
        "slots": frozenset({"weapon"}),
        "min_ilvl": 65,
        "bloodmark_tag": "conquerors_karui_mod",
        "patch_note": "1.0.1 fixed Sceptres with 'Bloodmarked by Komaki' not being Reforgeable.",
    },
    "Bloodstone of Sevira": {
        "slots": frozenset({"jewel"}),
        "min_ilvl": 0,
        "bloodmark_tag": "conquerors_vampire_jewel_mod",
    },
}

# PoE 2 1.0.1 Sanguar-exclusive Rare-replacing Essences (verified against Essences.datc64 & Mods.datc64).
SANGUAR_ESSENCES: dict[str, dict[str, Any]] = {
    "Essence of the Sanguar": {
        "replaces": True,
        "crafted": True,
        "sanguar_exclusive": True,
        "patch_added": "1.0.1",
        "side": "suffix",
        "ilvl": 63,
        "lo": 20,
        "hi": 30,
        "family": "corrupted_blood_empowered_spells",
        "text": "Empowered Spells inflict Corrupted Blood on Hit equal to #% of Damage Dealt",
        "eligible_weapons": frozenset({"wand", "staff"}),
        "item_classes": frozenset({"Wands", "Staves"}),
    },
    "Bloodbound Essence": {
        "replaces": True,
        "crafted": True,
        "sanguar_exclusive": True,
        "patch_added": "1.0.1",
        "side": "suffix",
        "ilvl": 63,
        "lo": 21,
        "hi": 27,
        "family": "corrupted_blood_crit_hits",
        "text": "Critical Hits with this weapon inflict Corrupted Blood on Hit equal to #% of Damage Dealt",
        "eligible_weapons": frozenset({
            "sword", "axe", "mace", "spear", "bow", "quarterstaff",
            "dagger", "crossbow", "flail", "talisman", "trap",
        }),
        "excluded_weapons": frozenset({"claw", "wand", "staff", "sceptre"}),
        "item_classes": frozenset({
            "One Hand Swords", "One Hand Axes", "One Hand Maces",
            "Two Hand Swords", "Two Hand Axes", "Two Hand Maces",
            "Spears", "Bows", "Quarterstaves", "Daggers",
            "Crossbows", "Flails", "Talismans", "Traps",
        }),
    },
}

# Notable PoE 2 1.0.1 craftable bases / socketables (verified against BaseItemTypes.datc64 & SoulCores.datc64).
PATCH_1_0_1_ITEMS: dict[str, dict[str, Any]] = {
    "Enriched Crimson Amulet": {
        "slot": "amulet",
        "drop_level": 65,
        "max_quality": 20,
        "allow_catalysts": True,
        "implicit": "life_regen_pct",
        "lo": 1.5,
        "hi": 3.0,
        "implicit_text": "Regenerate (1.5-3)% of Life per second",
        "patch_added": "1.0.1",
    },
    "Enriched Bloodstone Amulet": {
        "slot": "amulet",
        "drop_level": 65,
        "max_quality": 20,
        "allow_catalysts": True,
        "implicit": "max_life_pct",
        "lo": 5,
        "hi": 7,
        "implicit_text": "(5-7)% increased Maximum Life",
        "patch_added": "1.0.1",
    },
    "Bat Idol": {
        "slot": "idol",
        "drop_level": 65,
        "req_level": 50,
        "limited_to": 1,
        "source": "Hunting Grounds",
        "socket_slots": frozenset({"boots", "sceptre"}),
        "effects": {
            "boots": "Drop Blood Ground while moving, dealing 25% of your maximum Life per second as Physical Damage",
            "boots_bonded": "Regenerate 2% of maximum Life per second while Sprinting",
            "sceptre": "Minions Leech 8% of Physical Attack Damage as Life",
            "sceptre_bonded": "Minions Leeching Life from their Hits also causes you to Leech 25% of that much Life",
        },
        "patch_added": "1.0.1",
    },
}

_RING_WORD_RE = re.compile(r"\brings?\b", re.I)
_VEST_WORD_RE = re.compile(r"\bvests?\b", re.I)
_TRAP_WORD_RE = re.compile(r"\btraps?\b", re.I)


def classify_item_slot(base_or_slot: str | None) -> str | None:
    """Classify a PoE 2 item base or slot label into a canonical slot category.

    Returns one of: ``"ring"``, ``"amulet"``, ``"belt"``, ``"helmet"``, ``"boots"``,
    ``"gloves"``, ``"body_armour"``, ``"focus"``, ``"buckler"``, ``"shield"``,
    ``"quiver"``, ``"weapon"``, ``"idol"``, or ``None`` if unrecognized.
    """
    b = (base_or_slot or "").strip().lower()
    if not b:
        return None
    if "idol" in b:
        return "idol"
    if "quiver" in b:
        return "quiver"
    if "amulet" in b:
        return "amulet"
    if any(k in b for k in ("belt", "sash")):
        return "belt"
    if "buckler" in b:
        return "buckler"
    if any(k in b for k in ("focus", "foci")):
        return "focus"
    if any(k in b for k in ("shield", "targe")):
        return "shield"
    if any(k in b for k in (
        "helmet", "helm", "tiara", "circlet", "crown", "hood", "mask", "visage",
    )):
        return "helmet"
    if any(k in b for k in (
        "boots", "boot", "sandal", "greaves", "slipper", "shoes", "sabaton",
    )):
        return "boots"
    if any(k in b for k in (
        "gloves", "glove", "cuff", "gauntlet", "wrap", "mitts", "bracers", "vambraces",
    )):
        return "gloves"
    if any(k in b for k in (
        "body", "armour", "armor", "robe", "raiment", "regalia", "vestment", "coat",
        "plate", "brigandine", "tunic", "garb", "ringmail", "chainmail", "cuirass",
        "hauberk", "doublet", "mantle", "jacket",
    )) or _VEST_WORD_RE.search(b):
        return "body_armour"
    if any(k in b for k in (
        "wand", "sceptre", "staff", "staves", "bow", "crossbow", "mace", "sword", "axe",
        "dagger", "claw", "quarterstaff", "spear", "flail", "talisman", "weapon",
    )) or _TRAP_WORD_RE.search(b):
        return "weapon"
    if _RING_WORD_RE.search(b):
        return "ring"
    if any(k in b for k in ("jewel", "ruby", "sapphire", "emerald", "diamond", "time-lost")):
        return "jewel"
    return None


def _resolve_forgemark_rule(forgemark_name: str) -> dict[str, Any] | None:
    if forgemark_name in FORGEMARK_RULES:
        return FORGEMARK_RULES[forgemark_name]
    low = (forgemark_name or "").lower()
    for full_name, rule in FORGEMARK_RULES.items():
        if full_name.lower() == low:
            return rule
    return None


def is_forgemark_eligible(forgemark_name: str, base_or_slot: str) -> bool:
    """Return True iff `forgemark_name` is legal on `base_or_slot` in PoE 2 1.0.1."""
    rule = _resolve_forgemark_rule(forgemark_name)
    if rule is None:
        return False
    slot = classify_item_slot(base_or_slot)
    if slot is None:
        return False
    return slot in rule["slots"]


def is_sanguar_essence_eligible(essence_name: str, base_or_slot: str) -> bool:
    """Return True iff 1.0.1 Sanguar/Bloodbound Essence is legal on `base_or_slot`."""
    rule = SANGUAR_ESSENCES.get(essence_name)
    if rule is None:
        return False
    low = (base_or_slot or "").strip().lower()
    if not low or classify_item_slot(low) != "weapon":
        return False
    # Check quarterstaff before staff so Quarterstaves aren't misclassified as caster Staves!
    if "quarterstaff" in low or "quarterstaves" in low:
        return "quarterstaff" in rule["eligible_weapons"]
    if any(ex in low for ex in rule.get("excluded_weapons", ())):
        return False
    if any(tok in low for tok in rule["eligible_weapons"]):
        return True
    # Also handle plural Staves / Wands
    if "staves" in low and "staff" in rule["eligible_weapons"]:
        return True
    return False


def _resolve_bloodvial_rule(bloodvial_name: str) -> dict[str, Any] | None:
    if bloodvial_name in BLOODVIAL_RULES:
        return BLOODVIAL_RULES[bloodvial_name]
    low = (bloodvial_name or "").lower()
    if "bloodstone" in low and "sevira" in low:
        return BLOODVIAL_RULES["Bloodstone of Sevira"]
    for full_name, rule in BLOODVIAL_RULES.items():
        if full_name == "Bloodstone of Sevira":
            continue
        short = full_name.rsplit(" ", 1)[-1].lower()
        if short in low:
            return rule
    return None


def is_bloodvial_eligible(bloodvial_name: str, base_or_slot: str) -> bool:
    """Return True iff `bloodvial_name` is legal on `base_or_slot` in PoE 2 1.0.1."""
    rule = _resolve_bloodvial_rule(bloodvial_name)
    if rule is None:
        return False
    slot = classify_item_slot(base_or_slot)
    if slot is None:
        return False
    return slot in rule["slots"]


FLAT_FAMILIES = {"phys_att", "fire_att", "cold_att", "ltng_att"}
RES_FAMILIES = {"fire_res", "cold_res", "ltng_res"}
BRICK_FAMILIES = {
    "evasion", "accuracy", "fire_pct", "cold_pct", "ltng_pct", "chaos_pct",
    "life_regen", "mana_regen", "life_kill", "mana_kill", "light_radius",
    "life_leech", "mana_leech",
}
OMEN_POOL = {
    "Omen of Sovereign Necromancy": "ulaman",
    "Omen of the Sovereign": "ulaman",
    "Omen of Liege Necromancy": "amanamu",
    "Omen of the Liege": "amanamu",
    "Omen of Blackblooded Necromancy": "kurgal",
    "Omen of the Blackblooded": "kurgal",
}
# All 13 PoE 2 1.0.1 Jewellery Catalysts (Rings & Amulets; verified in CurrencyItems.datc64).
CATALYST_TAG_MAP = {
    "Flesh Catalyst": "life",
    "Neural Catalyst": "mana",
    "Reaver Catalyst": "attack",
    "Xoph's Catalyst": "fire",
    "Tul's Catalyst": "cold",
    "Esh's Catalyst": "lightning",
    "Uul-Netol's Catalyst": "physical",
    "Chayula's Catalyst": "chaos",
    "Adaptive Catalyst": "attribute",
    "Carapace Catalyst": "defence",
    "Sibilant Catalyst": "caster",
    "Skittering Catalyst": "speed",
    "Necrotic Catalyst": "minion",
}

# All 13 PoE 2 1.0.1 Refined Catalysts (Jewels ONLY; verified in CurrencyItems.datc64).
REFINED_CATALYST_TAG_MAP = {
    f"Refined {k}": v for k, v in CATALYST_TAG_MAP.items()
}


def load_json(path: str) -> Any:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _catalyst_base_gain(ilvl: int) -> int:
    raw = CATALYST_GAIN_SCALE * math.exp(-ilvl / CATALYST_GAIN_DECAY) - CATALYST_GAIN_OFFSET
    return int(math.floor(max(1.0, min(CATALYST_GAIN_MAX, raw)) + 0.5))


def catalyst_gain(ilvl: int, rng: random.Random | None = None) -> int:
    """Quality added by one catalyst at item level `ilvl` (estimate `catalyst_gain`)."""
    n = _catalyst_base_gain(ilvl)
    if n == 1 and (rng if rng is not None else random).random() < CATALYST_DOUBLE_GAIN_CHANCE:
        return 2
    return n


def catalyst_expected_gain(ilvl: int) -> float:
    """Deterministic expected quality gain per catalyst use at `ilvl`."""
    n = _catalyst_base_gain(ilvl)
    return 1.0 + CATALYST_DOUBLE_GAIN_CHANCE if n == 1 else float(n)


def catalyst_factor(quality: float, base_cap: int = CATALYST_BASE_QUALITY) -> float:
    """Omen of Catalysing Exaltation weight multiplier: 5x at 20% quality, 7.4x at 40% (estimate `catalyst_weight`)."""
    if quality <= 0:
        return 1.0
    return 1.0 + CATALYST_RATE * min(quality, base_cap) + CATALYST_RATE_ABOVE * max(quality - base_cap, 0)


def catalyst_scaled(value: float, quality: float, has_tag: bool) -> int:
    """Rolled stat value scaled by catalyst quality (rounds down, matching PoE 2)."""
    if quality <= 0 or not has_tag:
        return int(value)
    return int(math.floor(value * (100.0 + quality) / 100.0 + 1e-9))


def catalyst_quality_breakpoint(base_value: int, target_value: int) -> int:
    """Minimum integer catalyst quality % needed for `catalyst_scaled(base_value, Q, True) >= target_value`.

    Derived directly from PoE 2's integer-floor scaling `floor(val * (100 + Q) / 100)`:
    e.g. `+3 -> +4` requires `ceil(400 / 3) - 100 = 34%`, and `+2 -> +3` requires `50%`.
    """
    base = int(base_value)
    target = int(target_value)
    if base <= 0:
        raise ValueError(f"base_value must be positive, got {base_value!r}")
    if target <= base:
        return 0
    return (target * 100 + base - 1) // base - 100


def catalyst_expected_uses(ilvl: int, target_quality: float, current_quality: float = 0.0) -> int:
    """Expected number of catalysts needed to raise quality from `current_quality` to `target_quality` at `ilvl`."""
    remaining = max(0.0, float(target_quality) - float(current_quality))
    if remaining <= 0.0:
        return 0
    return int(math.ceil(remaining / catalyst_expected_gain(ilvl) - 1e-12))


def effective_restart_cost_with_3_to_1(
    base_cost: float,
    recycle_3_to_1: bool = False,
    corrupted: bool = False,
    reforge_fee: float = 0.0,
) -> float:
    """Effective replacement base cost with PoE 2 3-to-1 Reforging Bench recycling.

    Placing 3 uncorrupted bricked items of the same base type and item level into
    the Reforging Bench yields 1 fresh uncorrupted base of the same base type and
    minimum item level. Amortized across restarts, every 3 bricks return 1 fresh
    base, reducing effective replacement base cost by ``1/3`` to ``base_cost * (2/3)``
    (saving up to 33.3% on expensive ``i82+`` / Breach / Ancestral bases).

    Guards:
    - When ``recycle_3_to_1`` is False, returns ``base_cost`` unchanged.
    - When ``corrupted`` is True, returns ``base_cost`` unchanged (corrupted items
      cannot be placed in the Reforging Bench).
    - Negative ``base_cost`` or ``reforge_fee`` raises ``ValueError``.
    """
    cost = float(base_cost)
    fee = float(reforge_fee)
    if cost < 0.0:
        raise ValueError(f"base_cost must be non-negative, got {base_cost!r}")
    if fee < 0.0:
        raise ValueError(f"reforge_fee must be non-negative, got {reforge_fee!r}")
    if not recycle_3_to_1 or corrupted:
        return cost
    return cost * (2.0 / 3.0) + fee


def recycle_3_to_1_salvage_value(
    base_cost: float,
    recycle_3_to_1: bool = False,
    corrupted: bool = False,
    reforge_fee: float = 0.0,
) -> float:
    """Per-brick salvage credit recovered from 3-to-1 Reforging Bench recycling.

    Returns ``max(0.0, base_cost / 3.0 - reforge_fee)`` when ``recycle_3_to_1`` is
    enabled and the brick is uncorrupted; otherwise ``0.0``.
    """
    cost = float(base_cost)
    fee = float(reforge_fee)
    if cost < 0.0:
        raise ValueError(f"base_cost must be non-negative, got {base_cost!r}")
    if fee < 0.0:
        raise ValueError(f"reforge_fee must be non-negative, got {reforge_fee!r}")
    if not recycle_3_to_1 or corrupted:
        return 0.0
    return max(0.0, cost / 3.0 - fee)


def effective_bailout_value(
    base_cost: float = 0.0,
    bailout_value: float = 0.0,
    recycle_3_to_1: bool = False,
    corrupted: bool = False,
    reforge_fee: float = 0.0,
    partial_hit_resale: float = 0.0,
) -> float:
    """Optimal recovery value realized from an abandoned or bricked craft.

    Compares off-meta partial-hit trade resale (``max(bailout_value, partial_hit_resale)``)
    against 3-to-1 Reforging Bench base salvage (``base_cost / 3 - reforge_fee`` for
    uncorrupted bases) and returns the higher option, since a bricked item can either
    be sold on trade OR fed into the Reforging Bench, never both.
    """
    cost = float(base_cost)
    bv = float(bailout_value)
    phr = float(partial_hit_resale)
    fee = float(reforge_fee)
    if cost < 0.0:
        raise ValueError(f"base_cost must be non-negative, got {base_cost!r}")
    if bv < 0.0:
        raise ValueError(f"bailout_value must be non-negative, got {bailout_value!r}")
    if phr < 0.0:
        raise ValueError(f"partial_hit_resale must be non-negative, got {partial_hit_resale!r}")
    if fee < 0.0:
        raise ValueError(f"reforge_fee must be non-negative, got {reforge_fee!r}")
    resale = max(bv, phr)
    salvage = recycle_3_to_1_salvage_value(
        cost, recycle_3_to_1=recycle_3_to_1, corrupted=corrupted, reforge_fee=fee
    )
    return max(resale, salvage)


class Mod:
    __slots__ = (
        "family", "side", "tier", "ilvl", "value", "lo", "hi", "text", "tags",
        "crafted", "desecrated", "fractured", "unrevealed", "max_quality_bonus",
        "identity_pool",
    )

    def __init__(
        self,
        family: str,
        side: str,
        tier: int,
        ilvl: int,
        value: int,
        text: str,
        tags: Any = (),
        crafted: bool = False,
        desecrated: bool = False,
        fractured: bool = False,
        unrevealed: bool = False,
        lo: int | None = None,
        hi: int | None = None,
        max_quality_bonus: int = 0,
        identity_pool: tuple[str, ...] | list[str] = (),
    ):
        self.family = family
        self.side = side
        self.tier = tier
        self.ilvl = ilvl
        self.value = value
        self.lo = value if lo is None else lo
        self.hi = value if hi is None else hi
        self.text = text
        self.tags = set(tags)
        self.crafted = crafted
        self.desecrated = desecrated
        self.fractured = fractured
        self.unrevealed = unrevealed
        self.max_quality_bonus = max_quality_bonus
        self.identity_pool = tuple(identity_pool)

    def clone(self) -> "Mod":
        return Mod(
            self.family, self.side, self.tier, self.ilvl, self.value, self.text,
            self.tags, self.crafted, self.desecrated, self.fractured,
            self.unrevealed, self.lo, self.hi, self.max_quality_bonus,
            self.identity_pool,
        )

    def __repr__(self) -> str:
        flags = []
        if self.fractured:
            flags.append("[F]")
        if self.crafted:
            flags.append("[E]")
        if self.desecrated:
            flags.append("[D]" if not self.unrevealed else "[U]")
        t = f"T{self.tier}" if self.tier else ""
        txt = self.text.replace("#", str(self.value), 1)
        return f"{self.side[0].upper()} {t:>3} {txt} {''.join(flags)}".rstrip()


def mod_groups(row: dict[str, Any]) -> frozenset[str]:
    """The game mod groups of a pool row. "Strength|Dexterity" is one mod in two groups.

    An item never holds two mods that share a group. Rows without a group stand alone.
    """
    return frozenset((row.get("group") or row["family"]).split("|"))


_RANGE_RE = re.compile(r"\(([+-]?\d+(?:\.\d+)?)[\u2012\u2013\u2014\u2015-]([+-]?\d+(?:\.\d+)?)\)")
_NUMBER_RE = re.compile(r"[+-]?(?:\d+(?:\.\d+)?|#)")


def mod_template(text: str) -> str:
    """Mod text without its numbers, spacing or signs, so a rolled mod equals the pool row it came from."""
    s = _NUMBER_RE.sub("#", _RANGE_RE.sub("#", text.lower()))
    return re.sub(r"[^a-z#%]+", "", s).replace("#to#", "#")


def desecrated_row(row: dict[str, Any] | list[Any]) -> dict[str, Any]:
    """A Desecrated-only mod as a dict. Pool files may write it as
    `[family, text, lo, hi, item level = 65, weight = hidden, tags, group]`.
    """
    if isinstance(row, dict):
        weight = float(row.get("weight", 0) or 0)
        return {
            **row,
            "ilvl": int(row.get("ilvl", 65)),
            "weight_known": weight > 0 and bool(row.get("weight_known", weight > 1)),
            "tags": list(row.get("tags") or ()),
        }
    family, text, lo, hi, ilvl, weight, tags, group = [*row, *(65, 0, (), None)[len(row) - 4:]]
    return {
        "family": family, "group": group or family, "text": text, "lo": int(lo), "hi": int(hi), "ilvl": int(ilvl),
        "weight": weight, "weight_known": weight > 1, "tags": list(tags),
    }


class Pool:
    """Wrapper around a slot mod-pool JSON (e.g. data/ring_pool.json)."""

    def __init__(self, raw: dict[str, Any]):
        self.raw = raw
        self.prefixes: list[dict[str, Any]] = raw["prefixes"]
        self.suffixes: list[dict[str, Any]] = raw["suffixes"]
        self.essences: dict[str, dict[str, Any]] = raw.get("essences", {})
        self.desecrated: dict[str, dict[str, list[Any]]] = raw.get("desecrated", {})
        self.bases: dict[str, dict[str, Any]] = raw.get("bases", {})
        self._by_family: dict[str, tuple[str, dict[str, Any]]] = {}
        self._by_text: dict[str, list[tuple[str, str, dict[str, Any]]]] | None = None
        for side_key, side_name in (("prefixes", "prefix"), ("suffixes", "suffix")):
            for fam in raw[side_key]:
                self._by_family[fam["family"]] = (side_name, fam)
        self.exclusives: list[tuple[str, str, dict[str, Any]]] = [
            (lord, side, desecrated_row(row))
            for lord, sides in self.desecrated.items() for side, rows in sides.items() for row in rows
        ]
        self.has_hidden_weights = any(fam.get("weight_known") is False for _, fam in self._by_family.values())

        # Mods that share a game mod group exclude each other even when this pool names them separately
        # (Amulet "+# to Level of all Spell Skills" and "... Minion Skills" are one group).
        special = [row for _, _, row in self.exclusives] + list(raw.get("bloodmarks") or ())
        for essence in self.essences.values():
            special += [{**essence, "family": fam, "group": group} for fam, group in _essence_outcomes(essence, self._by_family)]
        self._groups: dict[str, frozenset[str]] = {}
        self._tags: dict[str, set[str]] = {}
        for row in [*(fam for _, fam in self._by_family.values()), *special]:
            name = str(row.get("family", ""))
            self._groups[name] = self._groups.get(name, frozenset()) | mod_groups({"family": name, **row})
            self._tags.setdefault(name, set(row.get("tags") or ()))
        self._rivals = {
            name: frozenset(other for other, theirs in self._groups.items() if not groups.isdisjoint(theirs))
            for name, groups in self._groups.items()
        }

    def __getitem__(self, key: str) -> Any:
        return self.raw[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self.raw.get(key, default)

    def find_family(self, name: str) -> tuple[str, dict[str, Any]]:
        if name in self._by_family:
            return self._by_family[name]
        raise KeyError(f"unknown family {name!r}")

    def groups_of(self, family: str) -> frozenset[str]:
        return self._groups.get(family) or frozenset((family,))

    def needs_two_group_rule(self, family: str, well: bool) -> bool:
        """Whether a held `family` excludes another mod only because one of them is in two groups.

        Two-group mods come from bones, so a held one-group mod meets them only in the Well of Souls.
        """
        mine = self.groups_of(family)
        rivals = [self._groups[f] for f in self._rivals.get(family, ()) if self._groups[f] != mine]
        return bool(rivals) and (len(mine) > 1 or (well and any(len(theirs) > 1 for theirs in rivals)))

    def excluded_by(self, families: set[str]) -> set[str]:
        """Return `families` plus every family that shares a mod group with one of them."""
        return families.union(*(self._rivals.get(f, ()) for f in families))

    def family_tags(self, name: str) -> set[str]:
        tags = set(self._tags.get(name, ()))
        if "defences" in tags:
            tags.add("defence")
        return tags

    def find_text(self, text: str) -> list[tuple[str, str, dict[str, Any]]]:
        """`(kind, side, row)` for every mod of this pool that reads like `text`, whatever its numbers.

        Kind is "ordinary", "desecrated", "bloodmark", or "essence" for a mod only an essence can add.
        """
        if self._by_text is None:
            self._by_text = {}
            rows = [("ordinary", side, fam) for side, fam in self._by_family.values()]
            rows += [("desecrated", side, row) for _, side, row in self.exclusives]
            rows += [("bloodmark", row["side"], row) for row in self.raw.get("bloodmarks") or ()]
            rows += [("essence", e["side"], e) for e in self.essences.values() if e.get("text") and e["family"] not in self._by_family]
            for kind, side, row in rows:
                same = self._by_text.setdefault(mod_template(row["text"]), [])
                if all(row["family"] != other["family"] for _, _, other in same):
                    same.append((kind, side, row))
        return self._by_text.get(mod_template(text), [])


def _essence_outcomes(essence: dict[str, Any], by_family: dict[str, Any]) -> list[tuple[str, str | None]]:
    """`(family, group)` for every mod an essence can add; its own `groups` win over the pool's."""
    groups = essence.get("groups") or {}
    names = essence.get("outcomes") or [essence["family"]]
    return [(n, groups.get(n) or (by_family[n][1].get("group") if n in by_family else None)) for n in names]


class Item:
    def __init__(self, base: str, ilvl: int, pool: Pool | dict[str, Any]):
        self.base = base
        self.ilvl = ilvl
        self.pool = pool if isinstance(pool, Pool) else Pool(pool)
        self.mods: list[Mod] = []
        self.quality: float = 0.0
        self.quality_tag: str | None = None
        base_info = self.pool.bases.get(base, {})
        slot = classify_item_slot(base)
        default_mp = 2 if (slot == "jewel" or "lament amulet" in base.lower()) else 3
        default_ms = 2 if slot == "jewel" else 3
        self.base_max_quality: int = int(base_info.get("max_quality", 20))
        self.rare_max_prefix: int = int(base_info.get("max_prefix", default_mp))
        self.rare_max_suffix: int = int(base_info.get("max_suffix", default_ms))
        self.max_crafted: int = int(base_info.get("max_crafted", 1))
        self.rarity: str = "normal"
        self.corrupted: bool = False
        self.cost: float = 0.0
        self.log: list[tuple[str, Any]] = []
        self.unread: list[str] = []  # mod lines `parse_item_text` did not recognise
        self.stage_reached: str = "start"
        self.exit_reason: str = "completed"

    @property
    def max_quality(self) -> int:
        bonus = sum(m.max_quality_bonus for m in self.mods)
        return self.base_max_quality + bonus

    def max_affixes(self, rarity: str | None = None) -> tuple[int, int]:
        r = rarity or self.rarity
        if r == "normal":
            return (0, 0)
        if r == "magic":
            return (1, 1)
        return (self.rare_max_prefix, self.rare_max_suffix)

    def clone(self) -> "Item":
        it = Item(self.base, self.ilvl, self.pool)
        it.mods = [m.clone() for m in self.mods]
        it.quality = self.quality
        it.quality_tag = self.quality_tag
        it.rarity = self.rarity
        it.corrupted = self.corrupted
        it.max_crafted = self.max_crafted
        it.cost = self.cost
        it.stage_reached = self.stage_reached
        it.exit_reason = self.exit_reason
        return it

    def side(self, s: str) -> list[Mod]:
        return [m for m in self.mods if m.side == s]

    def families(self) -> set[str]:
        return {m.family for m in self.mods if not m.unrevealed}

    def excluded_families(self) -> set[str]:
        """Families this item cannot gain: the ones it has and their mod-group siblings."""
        return self.pool.excluded_by(self.families())

    def estimates(self, well: bool = False) -> set[str]:
        """Estimates that decide which mods this item can gain, by an Exalt or (`well`) by a bone."""
        out = {"hidden_weights"} if self.pool.has_hidden_weights else set()
        if self.pool.raw.get("_patch_1_0_1_weights_scaled"):
            out.add("patch_weights")
        if any(self.pool.needs_two_group_rule(m.family, well) for m in self.mods):
            out.add("two_groups")
        return out

    def nmods(self) -> int:
        return len(self.mods)

    def max_slots(self, s: str) -> int:
        mp, ms = self.max_affixes()
        return mp if s == "prefix" else ms

    def open_side(self, s: str) -> bool:
        return len(self.side(s)) < self.max_slots(s)

    def open_slots(self, s: str) -> int:
        return max(0, self.max_slots(s) - len(self.side(s)))

    def has_crafted(self) -> bool:
        return sum(1 for m in self.mods if m.crafted) >= self.max_crafted

    def has_desecrated(self) -> bool:
        return any(m.desecrated for m in self.mods)

    def has_fractured(self) -> bool:
        return any(m.fractured for m in self.mods)

    def has_fm_veiled(self) -> bool:
        return any(
            m.unrevealed and m.family in ("__forgemark__", "__sanguar_upgrade__", "__bloodmark__")
            for m in self.mods
        )

    def has_bloodmark(self) -> bool:
        """Return True if the item already holds a pending unrevealed or revealed Bloodmark modifier."""
        bm_only = {
            str(b.get("family") or "")
            for b in (self.pool.raw.get("bloodmarks") or ())
            if b.get("family") and b["family"] not in self.pool._by_family
        }
        for m in self.mods:
            if m.family == "__bloodmark__":
                return True
            if "bloodmark" in m.tags or any(str(t).startswith("conquerors_") for t in m.tags):
                return True
            if not m.crafted and not m.desecrated and m.family in bm_only:
                return True
        return False

    def mod_has_quality_tag(self, m: Mod) -> bool:
        """Return True if `m` carries this item's active catalyst `quality_tag`."""
        if not self.quality_tag:
            return False
        if self.quality_tag in m.tags:
            return True
        return self.quality_tag == "defence" and "defences" in m.tags

    def scaled_value(self, m: Mod) -> int:
        """Return `m.value` scaled by this item's active catalyst quality (floor-rounded)."""
        return catalyst_scaled(m.value, self.quality, self.mod_has_quality_tag(m))

    def mod_tags(self) -> set[str]:
        out: set[str] = set()
        for m in self.mods:
            out.update(m.tags)
        return out

    def candidates(
        self,
        side: str,
        min_ilvl: int = 0,
        homogenise: bool = False,
        bias_tag: str | None = None,
        bias_factor: float = 1.0,
        family_exemption: bool = True,
        blocked_families: set[str] | None = None,
    ) -> list[tuple[dict[str, Any], list[Any], float]]:
        """Return list of `(family_dict, tier_tuple, effective_weight)` rollable on `side`.

        Implements PoE 2's confirmed Minimum Modifier Level family-exemption rule:
        if no tier of an eligible family reaches `min_ilvl`, the highest tier the
        item can roll stays in the pool rather than deleting the family.
        """
        out: list[tuple[dict[str, Any], list[Any], float]] = []
        have = self.families()
        if blocked_families:
            have = have | set(blocked_families)
        have = self.pool.excluded_by(have)
        have_tags = self.mod_tags() if homogenise else None
        ilvl = self.ilvl
        for fam in self.pool[side + "es"]:
            if fam["family"] in have:
                continue
            fam_tags = self.pool.family_tags(fam["family"])
            if have_tags is not None and have_tags.isdisjoint(fam_tags):
                continue
            tiers = [t for t in fam["tiers"] if min_ilvl <= t[1] <= ilvl and t[4] > 0]
            if not tiers:
                # Family Retention: the highest tier the item can roll stays in the pool.
                below = [t for t in fam["tiers"] if t[1] <= ilvl and t[4] > 0] if family_exemption else []
                if not below:
                    continue
                tiers = [max(below, key=lambda t: t[1])]

            mult = bias_factor if (bias_tag and bias_tag in fam_tags) else 1.0
            out += [(fam, t, float(t[4]) * mult) for t in tiers]
        return out

    def roll_candidates(
        self,
        side: str | None = None,
        min_ilvl: int = 0,
        bias_tag: str | None = None,
        bias_factor: float = 1.0,
        homogenise: bool = False,
        family_exemption: bool = True,
        blocked_families: set[str] | None = None,
        side_split: bool = False,
    ) -> list[tuple[str, dict[str, Any], list[Any], float]]:
        """Return candidate `(side, family_dict, tier_tuple, effective_weight)` rows.

        When `side_split=True` and both prefix and suffix have open slots and positive
        eligible weight, weights are rescaled so prefix and suffix each carry exactly
        50% of the total selection probability (while preserving total pool weight).
        """
        sides = [side] if side else [s for s in ("prefix", "suffix") if self.open_side(s)]
        cands: list[tuple[str, dict[str, Any], list[Any], float]] = []
        for s in sides:
            if self.open_side(s):
                for fam, t, w in self.candidates(
                    s,
                    min_ilvl=min_ilvl,
                    homogenise=homogenise,
                    bias_tag=bias_tag,
                    bias_factor=bias_factor,
                    family_exemption=family_exemption,
                    blocked_families=blocked_families,
                ):
                    cands.append((s, fam, t, w))
        if side_split and side is None and len(sides) == 2:
            wp = sum(w for s, _, _, w in cands if s == "prefix")
            ws = sum(w for s, _, _, w in cands if s == "suffix")
            if wp > 0 and ws > 0:
                tot = wp + ws
                scale_p = 0.5 * tot / wp
                scale_s = 0.5 * tot / ws
                cands = [
                    (s, fam, t, w * (scale_p if s == "prefix" else scale_s))
                    for s, fam, t, w in cands
                ]
        return cands

    def roll(
        self,
        side: str | None = None,
        min_ilvl: int = 0,
        bias_tag: str | None = None,
        bias: float = 1.0,
        homogenise: bool = False,
        family_exemption: bool = True,
        rng: random.Random | None = None,
        blocked_families: set[str] | None = None,
        side_split: bool = False,
    ) -> Mod | None:
        cands = self.roll_candidates(
            side=side,
            min_ilvl=min_ilvl,
            bias_tag=bias_tag,
            bias_factor=bias,
            homogenise=homogenise,
            family_exemption=family_exemption,
            blocked_families=blocked_families,
            side_split=side_split,
        )
        if not cands:
            return None
        weights = [w for _, _, _, w in cands]
        r = rng if rng is not None else random
        side_name, fam, t, _ = r.choices(cands, weights)[0]
        tier, ilvl, lo, hi, _ = t
        val = r.randint(lo, hi)
        m = Mod(
            fam["family"], side_name, tier, ilvl, val, fam["text"],
            fam.get("tags", []), lo=lo, hi=hi,
        )
        self.mods.append(m)
        return m

    def desecrated_candidates(
        self,
        side: str,
        poolname: str | None = None,
        include_normal: bool | None = None,
        lich_weight: float = HIDDEN_WEIGHT,
        min_ilvl: int = 0,
        family_exemption: bool = True,
        blocked_families: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Every mod the Well of Souls could offer on `side`; `well.Well` turns them into odds.

        Desecrated-only mods (of one Lord when `poolname` is "ulaman", "amanamu" or "kurgal") have
        `is_lich` set. Hidden weights become `lich_weight`, so those weights only compare such mods
        with each other. `include_normal` adds the ordinary mods, by default when no Lord is given.
        """
        have = self.families()
        if blocked_families:
            have = have | set(blocked_families)
        have = self.pool.excluded_by(have)
        if include_normal is None:
            include_normal = poolname is None
        entries: list[dict[str, Any]] = [
            {
                "family": row["family"],
                "group": row.get("group") or row["family"],
                "side": side,
                "tier": 0,
                "ilvl": row["ilvl"],
                "lo": row["lo"],
                "hi": row["hi"],
                "text": row["text"],
                "tags": row["tags"],
                "weight": float(row["weight"] if row["weight_known"] else lich_weight),
                "is_lich": True,
            }
            for lord, row_side, row in self.pool.exclusives
            if row_side == side and poolname in (None, lord) and row["family"] not in have and row["ilvl"] <= self.ilvl
        ]

        if include_normal:
            for fam_dict, t, w in self.candidates(
                side,
                min_ilvl=min_ilvl,
                family_exemption=family_exemption,
                blocked_families=blocked_families,
            ):
                tier, ilvl, lo, hi, _ = t
                entries.append({
                    "family": fam_dict["family"],
                    "group": fam_dict.get("group") or fam_dict["family"],
                    "side": side,
                    "tier": tier,
                    "ilvl": ilvl,
                    "lo": lo,
                    "hi": hi,
                    "text": fam_dict["text"],
                    "tags": list(fam_dict.get("tags", [])),
                    "weight": float(w),
                    "is_lich": False,
                })
        return entries

    def remove(self, m: Mod) -> None:
        self.mods.remove(m)

    # --- features for valuation & gate expressions -----------------------------
    def features(self) -> dict[str, Any]:
        f: dict[str, Any] = dict(
            base=self.base,
            ilvl=self.ilvl,
            rarity_item=self.rarity,
            life=0,
            mana=0,
            allres=0,
            res=0,
            nres=0,
            tres=0,
            chaos=0,
            hyb=0,
            rarity=0,
            rarity_total=0,
            flats=0,
            t1flats=0,
            t2flats=0,
            t3flats=0,
            phys=0,
            fire=0,
            cold=0,
            ltng=0,
            cast=0,
            attack_speed=0,
            skill_speed=0,
            spell_full_es=0,
            evasion=0,
            accuracy=0,
            accuracy_val=0,
            attr=0,
            str=0,
            dex=0,
            int=0,
            leech_amt=0,
            nmods=len(self.mods),
            bricks=0,
            quality=self.quality,
            max_quality=self.max_quality,
            nprefix=len(self.side("prefix")),
            nsuffix=len(self.side("suffix")),
            desecrated=0,
            essence=0,
            fractured=0,
            open_prefix=self.open_slots("prefix"),
            open_suffix=self.open_slots("suffix"),
            good_suffix=0,
            t1_res=0,
            t2_res=0,
            cost=self.cost,
        )
        for m in self.mods:
            if m.unrevealed:
                if m.desecrated:
                    f["desecrated"] = 1
                continue
            v = self.scaled_value(m)
            fam = m.family
            if fam == "life":
                f["life"] = v
            elif fam == "mana":
                f["mana"] = v
            elif fam == "all_res":
                f["allres"] = v
                if m.tier == 1:
                    f["t1_res"] += 1
                if m.tier and m.tier <= 2:
                    f["t2_res"] += 1
                if v >= 12:
                    f["good_suffix"] += 1
            elif fam in RES_FAMILIES:
                f["nres"] += 1
                f["tres"] += v
                f["res"] = max(f["res"], v)
                if m.tier == 1:
                    f["t1_res"] += 1
                if m.tier and m.tier <= 2:
                    f["t2_res"] += 1
                if v >= 30:
                    f["good_suffix"] += 1
            elif fam == "chaos_res":
                f["chaos"] += v
                if v >= 18:
                    f["good_suffix"] += 1
            elif fam.startswith("hyb_"):
                f["hyb"] = 1
                f["chaos"] += v
                f["nres"] += 1
                f["tres"] += v
                f["res"] = max(f["res"], v)
                f["good_suffix"] += 1
            elif fam in ("rarity_p", "rarity_s"):
                f["rarity"] += v
                if fam == "rarity_s" and v >= 15:
                    f["good_suffix"] += 1
            elif fam in FLAT_FAMILIES:
                f["flats"] += 1
                if m.tier == 1:
                    f["t1flats"] += 1
                if m.tier and m.tier <= 2:
                    f["t2flats"] += 1
                if m.tier and m.tier <= 3:
                    f["t3flats"] += 1
                key = {"phys_att": "phys", "fire_att": "fire", "cold_att": "cold", "ltng_att": "ltng"}[fam]
                f[key] = v
            elif fam == "cast_speed":
                f["cast"] = v
            elif fam == "attack_speed":
                f["attack_speed"] = v
                f["good_suffix"] += 1
            elif fam == "skill_speed":
                f["skill_speed"] = v
                f["good_suffix"] += 1
            elif fam == "spell_full_es":
                f["spell_full_es"] = v
            elif fam == "evasion":
                f["evasion"] = v
            elif fam == "accuracy":
                f["accuracy"] = 1
                f["accuracy_val"] = v
            elif fam in ("str", "dex", "int", "all_attr"):
                f["attr"] += v * (3 if fam == "all_attr" else 1)
                if fam in ("str", "dex", "int"):
                    f[fam] = v
                if v >= 24 or (fam == "all_attr" and v >= 10):
                    f["good_suffix"] += 1
            elif fam in ("life_leech_amt", "mana_leech_amt"):
                f["leech_amt"] = v
            if fam in BRICK_FAMILIES:
                f["bricks"] += 1
            if m.desecrated:
                f["desecrated"] = 1
            if m.crafted:
                f["essence"] = 1
            if m.fractured:
                f["fractured"] = 1
        base = self.pool.bases.get(self.base, {})
        f["rarity_total"] = f["rarity"] + (
            (base["lo"] + base["hi"]) / 2 if base.get("implicit") == "rarity" else 0
        )
        return f

    def __str__(self) -> str:
        qtag = f"/{self.quality_tag}" if self.quality_tag else ""
        head = f"{self.rarity} {self.base} i{self.ilvl} q{int(self.quality)}{qtag} cost={self.cost:.1f}ex"
        mods_str = "\n  ".join(
            repr(m) for m in sorted(self.mods, key=lambda m: (m.side != "prefix", m.family))
        )
        return head + ("\n  " + mods_str if mods_str else "\n  (no mods)")


@lru_cache(maxsize=1024)
def _compile_expr(expr: str) -> CodeType:
    # eval() strips leading blanks from a string but compile() does not.
    return compile(expr.lstrip(" \t"), "<string>", "eval")


def evaluate_expr(expr: str, feats: dict[str, Any]) -> bool:
    try:
        return bool(eval(_compile_expr(expr), {"__builtins__": {}}, dict(feats)))
    except Exception as e:
        raise SystemExit(f"bad expression {expr!r}: {e}") from e


class Valuer:
    def __init__(self, rules: dict[str, Any]):
        self.rules = rules["rules"]

    def value(self, item: Item) -> tuple[float, float, str]:
        f = item.features()
        for r in self.rules:
            if evaluate_expr(r["when"], f):
                return float(r["floor"]), float(r["patient"]), r["name"]
        return 0.0, 0.0, "unvalued"


# --- In-game Ctrl+C item parser ----------------------------------------------
_MOD_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("minion_life", re.compile(r"Minions have\s+(\d+)%\s+increased maximum Life", re.I)),
    ("minion_command_damage", re.compile(r"Minions deal\s+(\d+)%\s+increased Damage with Command Skills", re.I)),
    ("minion_damage", re.compile(r"Minions deal\s+(\d+)%\s+increased Damage\b", re.I)),
    ("minion_melee_splash", re.compile(r"Minions'?\s+Strikes have Melee Splash", re.I)),
    ("puppet_master_chance", re.compile(r"(\d+)%\s+chance to gain.*Puppet Master", re.I)),
    ("corrupted_blood_empowered_spells", re.compile(r"Empowered Spells inflict Corrupted Blood.*?(\d+)%", re.I)),
    ("corrupted_blood_crit_hits", re.compile(r"Critical Hits with this weapon inflict Corrupted Blood.*?(\d+)%", re.I)),
    ("temp_minion_limit", re.compile(r"Temporary Minion Skills have\s+\+(\d+)\s+to Limit of Minions summoned", re.I)),
    ("spirit_reservation_efficiency", re.compile(r"(\d+)%\s+increased Spirit Reservation Efficiency", re.I)),
    ("gem_level_minion", re.compile(r"\+(\d+)\s+to Level of all Minion Skills", re.I)),
    ("gem_level_spell", re.compile(r"\+(\d+)\s+to Level of all Spell Skills", re.I)),
    ("gem_level_melee", re.compile(r"\+(\d+)\s+to Level of all Melee Skills", re.I)),
    ("gem_level_projectile", re.compile(r"\+(\d+)\s+to Level of all Projectile Skills", re.I)),
    ("gem_level_trap", re.compile(r"\+(\d+)\s+to Level of all Trap Skills", re.I)),
    ("move_speed", re.compile(r"^(\d+)%\s+increased Movement Speed", re.I)),
    ("spirit", re.compile(r"^\+(\d+)\s+to Spirit\b", re.I)),
    ("armour", re.compile(r"^\+(\d+)\s+to Armour\b", re.I)),
    ("inc_armour", re.compile(r"^(\d+)%\s+increased Armour(?!\s+and)", re.I)),
    ("flat_es", re.compile(r"^\+(\d+)\s+to maximum Energy Shield", re.I)),
    ("energyshieldpercent", re.compile(r"^(\d+)%\s+increased maximum Energy Shield", re.I)),
    ("inc_es", re.compile(r"^(\d+)%\s+increased Energy Shield(?!\s+Recharge)", re.I)),
    ("energyshieldregeneration", re.compile(r"^(\d+)%\s+increased Energy Shield Recharge Rate", re.I)),
    ("life", re.compile(r"^\+(\d+)\s+to maximum Life", re.I)),
    ("maximumlifeincreasepercent", re.compile(r"^(\d+)%\s+increased maximum Life", re.I)),
    ("mana", re.compile(r"^\+(\d+)\s+to maximum Mana", re.I)),
    ("maximummanaincreasepercent", re.compile(r"^(\d+)%\s+increased maximum Mana", re.I)),
    ("evasion", re.compile(r"^\+(\d+)\s+to Evasion Rating", re.I)),
    ("accuracy", re.compile(r"^\+(\d+)\s+to Accuracy Rating", re.I)),
    ("phys_att", re.compile(r"Adds\s+(\d+)\s+to\s+(\d+)\s+Physical Damage to Attacks", re.I)),
    ("fire_att", re.compile(r"Adds\s+(\d+)\s+to\s+(\d+)\s+Fire Damage to Attacks", re.I)),
    ("cold_att", re.compile(r"Adds\s+(\d+)\s+to\s+(\d+)\s+Cold Damage to Attacks", re.I)),
    ("ltng_att", re.compile(r"Adds\s+(\d+)\s+to\s+(\d+)\s+Lightning Damage to Attacks", re.I)),
    ("all_res", re.compile(r"^\+(\d+)%\s+to all Elemental Resistances", re.I)),
    ("hyb_fire_chaos", re.compile(r"^\+(\d+)%\s+to Fire and Chaos Resistances", re.I)),
    ("hyb_cold_chaos", re.compile(r"^\+(\d+)%\s+to Cold and Chaos Resistances", re.I)),
    ("hyb_ltng_chaos", re.compile(r"^\+(\d+)%\s+to Lightning and Chaos Resistances", re.I)),
    ("fire_res", re.compile(r"^\+(\d+)%\s+to Fire Resistance", re.I)),
    ("cold_res", re.compile(r"^\+(\d+)%\s+to Cold Resistance", re.I)),
    ("ltng_res", re.compile(r"^\+(\d+)%\s+to Lightning Resistance", re.I)),
    ("chaos_res", re.compile(r"^\+(\d+)%\s+to Chaos Resistance", re.I)),
    ("rarity_s", re.compile(r"^(\d+)%\s+increased Rarity of Items found", re.I)),
    ("attack_speed", re.compile(r"^(\d+)%\s+increased Attack Speed", re.I)),
    ("skill_speed", re.compile(r"^(\d+)%\s+increased Skill Speed", re.I)),
    ("cast_speed", re.compile(r"^(\d+)%\s+increased Cast Speed", re.I)),
    ("spelldamage", re.compile(r"^(\d+)%\s+increased Spell Damage", re.I)),
    ("spellcriticalstrikechanceincrease", re.compile(r"^(\d+)%\s+increased Critical Spell Chance", re.I)),
    ("criticalstrikechanceincrease", re.compile(r"^(\d+)%\s+increased Critical Hit Chance", re.I)),
    ("criticalstrikemultiplier", re.compile(r"^\+(\d+)%\s+to Critical Damage Bonus", re.I)),
    ("str", re.compile(r"^\+(\d+)\s+to Strength(?!\s+and)", re.I)),
    ("dex", re.compile(r"^\+(\d+)\s+to Dexterity(?!\s+and)", re.I)),
    ("int", re.compile(r"^\+(\d+)\s+to Intelligence", re.I)),
    ("all_attr", re.compile(r"^\+(\d+)\s+to all Attributes", re.I)),
    ("fire_pct", re.compile(r"^(\d+)%\s+increased Fire Damage", re.I)),
    ("cold_pct", re.compile(r"^(\d+)%\s+increased Cold Damage", re.I)),
    ("ltng_pct", re.compile(r"^(\d+)%\s+increased Lightning Damage", re.I)),
    ("chaos_pct", re.compile(r"^(\d+)%\s+increased Chaos Damage", re.I)),
    ("life_regen", re.compile(r"(\d+(?:\.\d+)?)\s+Life Regeneration", re.I)),
    ("mana_regen", re.compile(r"^(\d+)%\s+increased Mana Regeneration", re.I)),
    ("life_leech", re.compile(r"Leech\s+(\d+(?:\.\d+)?)%.*as Life", re.I)),
    ("mana_leech", re.compile(r"Leech\s+(\d+(?:\.\d+)?)%.*as Mana", re.I)),
    ("life_kill", re.compile(r"Gain\s+(\d+)\s+Life per Enemy Killed", re.I)),
    ("mana_kill", re.compile(r"Gain\s+(\d+)\s+Mana per Enemy Killed", re.I)),
    ("light_radius", re.compile(r"^(\d+)%\s+increased Light Radius", re.I)),
]

_FAMILY_ALIASES: dict[str, tuple[str, ...]] = {
    "str": ("strength",),
    "dex": ("dexterity",),
    "int": ("intelligence",),
    "all_attr": ("allattributes",),
    "armour": ("localincreasedphysicaldamagereductionrating", "localincreasedarmour", "increasedarmour"),
    "inc_armour": ("localincreasedphysicaldamagereductionratingpercent", "localincreasedarmourpercent"),
    "minion_life": ("minionlife", "minionmaximumlife"),
    "minion_command_damage": ("minioncommandskilldamage", "miniondamagecommandskills"),
    "minion_damage": ("miniondamage",),
    "minion_melee_splash": ("minionmeleesplash", "minionsstrikeshavemeleesplash"),
    "temp_minion_limit": ("temporaryminionlimit", "minionlimit"),
    "spirit_reservation_efficiency": ("spiritreservationefficiency", "minionreservationefficiency", "reservationefficiency"),
    "attack_speed": ("increasedattackspeed",),
    "accuracy": ("increasedaccuracy",),
    "evasion": ("increasedevasionrating",),
    "phys_att": ("physicaldamage",),
    "fire_att": ("firedamage",),
    "cold_att": ("colddamage",),
    "ltng_att": ("lightningdamage",),
    "fire_pct": ("firedamagepercentage",),
    "cold_pct": ("colddamagepercentage",),
    "ltng_pct": ("lightningdamagepercentage",),
    "chaos_pct": ("increasedchaosdamage",),
    "life_regen": ("liferegeneration",),
    "mana_regen": ("manaregeneration",),
    "life_leech": ("lifeleech",),
    "mana_leech": ("manaleech",),
    "life_kill": ("lifegainedfromenemydeath",),
    "mana_kill": ("managainedfromenemydeath",),
}

_METADATA_BLOCK_PREFIXES: tuple[str, ...] = (
    "item class:",
    "rarity:",
    "requirements:",
    "requires:",
    "requires ",
    "item level:",
    "sockets:",
    "quality:",
    "quality (",
    "note:",
    "place into ",
    "right click ",
    "armour:",
    "energy shield:",
    "evasion rating:",
    "block chance:",
    "physical damage:",
    "elemental damage:",
    "chaos damage:",
    "critical hit chance:",
    "attacks per second:",
    "weapon range:",
    "spirit:",
)

_FOOTER_BLOCKS: set[str] = {
    "corrupted",
    "mirrored",
    "unidentified",
    "split",
    "synthesised item",
}

_UNSCALABLE_RE = re.compile(r"\s*[\u2012\u2013\u2014\u2015-]\s*unscalable\s+value\s*$", re.I)

_DEFAULT_SUFFIX_FAMILIES: set[str] = {
    "rarity_s",
    "attack_speed",
    "skill_speed",
    "cast_speed",
    "gem_level_minion",
    "spirit_reservation_efficiency",
    "fire_res",
    "cold_res",
    "ltng_res",
    "chaos_res",
    "all_res",
    "str",
    "dex",
    "int",
    "all_attr",
}


def _resolve_pool_family(pool: Pool, fam_name: str) -> str:
    if fam_name in pool._by_family:
        return fam_name
    for alt in _FAMILY_ALIASES.get(fam_name, ()):
        if alt in pool._by_family:
            return alt
    return fam_name


def _infer_tier(
    pool: Pool,
    fam_name: str,
    val: int,
    hint_side: str | None = None,
) -> tuple[str, str, int, int, int, int, str, list[str]]:
    resolved = _resolve_pool_family(pool, fam_name)
    if resolved in pool._by_family:
        side, fam = pool.find_family(resolved)
        best = fam["tiers"][0]
        for t in fam["tiers"]:
            if t[2] <= val <= t[3]:
                best = t
                break
            if abs((t[2] + t[3]) / 2 - val) < abs((best[2] + best[3]) / 2 - val):
                best = t
        return resolved, side, best[0], best[1], best[2], best[3], fam["text"], fam.get("tags", [])
    if hint_side in ("prefix", "suffix"):
        side = hint_side
    else:
        side = "suffix" if fam_name in _DEFAULT_SUFFIX_FAMILIES or fam_name.startswith("hyb_") else "prefix"
    return resolved, side, 1, 65, val, val, f"{resolved} #", list(pool.family_tags(resolved))


def _find_exact_mod(pool: Pool, line: str, side: str | None) -> tuple[str, str, dict[str, Any]] | None:
    """The one mod of the pool that reads like `line`, or None when there is none or more than one."""
    found = [f for f in pool.find_text(line) if side in (None, f[1])]
    return found[0] if len(found) == 1 else None


def _exact_mod(pool: Pool, found: tuple[str, str, dict[str, Any]], line: str) -> Mod:
    kind, side, row = found
    adds = re.search(r"(\d+(?:\.\d+)?) to (\d+(?:\.\d+)?)", line)
    numbers = adds.groups() if adds else re.findall(r"[+-]?\d+(?:\.\d+)?", line)[:1]
    value = int(round(sum(float(n) for n in numbers) / len(numbers))) if numbers else 1
    if kind == "ordinary":
        family, side, tier, ilvl, lo, hi, text, tags = _infer_tier(pool, row["family"], value)
        return Mod(family, side, tier, ilvl, value, text, tags, lo=lo, hi=hi)
    tags = [*(("bloodmark",) if kind == "bloodmark" else ()), *(row.get("tags") or ())]
    return Mod(
        row["family"], side, 0, int(row["ilvl"]), value, row["text"], tags, lo=row["lo"], hi=row["hi"],
        desecrated=kind == "desecrated",
        crafted=kind == "essence",
        fractured=bool(row.get("fractured", False)) if kind == "essence" else False,
        max_quality_bonus=int(row.get("max_quality_bonus", 0)) if kind == "essence" else 0,
    )


def _pattern_mod(it: Item, line: str, side: str | None) -> Mod | None:
    """Read a line the pool has no single mod for: Rarity on both sides, or a mod missing from this pool."""
    for family, pattern in _MOD_PATTERNS:
        m = pattern.search(line)
        if not m:
            continue
        numbers = [float(g) for g in m.groups()]
        value = int(round(sum(numbers) / len(numbers))) if numbers else 1
        if family == "rarity_s" and (side == "prefix" or (side is None and "rarity_s" in it.families())):
            family = "rarity_p"
        family, side, tier, ilvl, lo, hi, text, tags = _infer_tier(it.pool, family, value, hint_side=side)
        return Mod(family, side, tier, ilvl, value, text, tags, lo=lo, hi=hi)
    return None


def parse_item_text(text: str, pool: Pool, default_base: str = "Gold Ring", default_ilvl: int = 82) -> Item:
    """Parse either full PoE 2 Ctrl+C / Alt+Ctrl+C clipboard text, PoB text, or semicolon-separated mods."""
    lines = [ln.strip() for ln in re.split(r"[\r\n;]+", text) if ln.strip()]
    base = default_base
    ilvl = default_ilvl
    rarity = None
    corrupted = False
    quality = 0
    quality_tag = None

    for ln in lines:
        if ln == "Corrupted":
            corrupted = True
        elif ln.startswith("Rarity:"):
            rarity = ln.split(":", 1)[1].strip().lower()
        elif ln.startswith("Item Level:"):
            m = re.search(r"(\d+)", ln)
            if m:
                ilvl = int(m.group(1))
        elif ln.startswith("Quality"):
            m = re.search(r"\+(\d+)%", ln)
            if m:
                quality = int(m.group(1))
            tm = re.search(r"\(([^)]+)\)", ln)
            if tm:
                qname = tm.group(1).lower()
                for tag in ("attack", "physical", "fire", "cold", "lightning", "chaos", "life", "mana", "defence", "attribute", "caster", "speed", "minion"):
                    if tag in qname:
                        quality_tag = tag
                        break
        else:
            for b in pool.bases:
                if b.lower() == ln.lower():
                    base = b
                    break

    it = Item(base, ilvl, pool)
    it.corrupted = corrupted
    it.quality = quality
    it.quality_tag = quality_tag

    # Parse ALL explicit/desecrated/crafted/fractured mod blocks when -------- separators are present,
    # skipping metadata, property, footer, and implicit/rune/enchant sections without dropping earlier mod blocks.
    mod_blocks: list[list[str]]
    if "--------" in text:
        blocks = [b.strip() for b in text.split("--------") if b.strip()]
        mod_blocks = []
        for b in blocks:
            low_b = b.lower()
            if low_b.startswith(_METADATA_BLOCK_PREFIXES) or low_b in _FOOTER_BLOCKS:
                continue
            mod_blocks.append([ln.strip() for ln in b.splitlines() if ln.strip()])
    else:
        mod_blocks = [[ln for ln in lines if not ln.lower().startswith(_METADATA_BLOCK_PREFIXES)]]

    for block_lines in mod_blocks:
        skip_header = False
        hdr_fractured = False
        hdr_desecrated = False
        hdr_crafted = False
        hdr_side: str | None = None
        # Lines after the first header belong to it, so a mod's own lines are always together there.
        read: list[tuple[str, str | None, int, bool, bool, bool]] = []
        header = 0
        for ln in block_lines:
            if ln.startswith("{") and ln.endswith("}") and "}" not in ln[1:-1]:
                low_h = ln.lower()
                skip_header = any(k in low_h for k in ("implicit", "rune", "enchant"))
                hdr_fractured = "fractured" in low_h
                hdr_desecrated = "desecrated" in low_h
                hdr_crafted = "crafted" in low_h
                if "prefix" in low_h:
                    hdr_side = "prefix"
                elif "suffix" in low_h:
                    hdr_side = "suffix"
                else:
                    hdr_side = None
                header += 1
                continue
            low_ln = ln.lower()
            if skip_header or any(
                tok in low_ln for tok in ("(implicit)", "(rune)", "(enchant)", "{implicit}", "{rune}", "{enchant}")
            ):
                continue
            fractured = hdr_fractured or ("(fractured)" in low_ln) or ("{fractured}" in low_ln)
            desecrated = hdr_desecrated or ("(desecrated)" in low_ln) or ("{desecrated}" in low_ln)
            crafted = hdr_crafted or ("(crafted)" in low_ln) or ("{crafted}" in low_ln)
            clean = re.sub(r"\{[^}]*\}", "", ln)
            clean = re.sub(r"\([^)]*\)", "", clean)
            clean = _UNSCALABLE_RE.sub("", clean)
            clean = re.sub(r"\s+", " ", clean).strip()
            read.append((clean, hdr_side, header, fractured, desecrated, crafted))

        while read:
            clean, side, header, fractured, desecrated, crafted = read.pop(0)
            found = _find_exact_mod(pool, clean, side)
            # A mod can take two lines. Without headers, only join lines that are not both mods of their own.
            if read and read[0][2] == header and (header or not (found and _find_exact_mod(pool, read[0][0], side))):
                for both in (f"{clean} {read[0][0]}", f"{read[0][0]} {clean}"):
                    joined = _find_exact_mod(pool, both, side)
                    if joined:
                        clean, found = both, joined
                        read.pop(0)
                        break
            mod = _exact_mod(pool, found, clean) if found else _pattern_mod(it, clean, side)
            if mod:
                mod.fractured |= fractured
                mod.desecrated |= desecrated
                mod.crafted |= crafted
                it.mods.append(mod)
            elif header or re.search(r"\d", clean):
                it.unread.append(clean)

    # Collapse PoE2 two-line hybrid ES + Mana / ES + Life modifiers when a second `inc_es` line
    # accompanies a `mana` or `life` line (e.g., Focus/Helmet `(21-42)% inc ES` + `+(17-39) Mana`).
    inc_es_mods = [m for m in it.mods if m.family == "inc_es"]
    if len(inc_es_mods) >= 2:
        smaller_es = min(inc_es_mods, key=lambda m: m.value)
        for pair_fam, hyb_fam in (("mana", "baselocaldefencesandmana"), ("life", "baselocaldefencesandlife")):
            if hyb_fam not in pool._by_family:
                continue
            pair_mod = next((m for m in it.mods if m.family == pair_fam), None)
            if pair_mod is not None:
                it.mods.remove(smaller_es)
                it.mods.remove(pair_mod)
                rf, side, tier, milvl, lo, hi, mtext, tags = _infer_tier(pool, hyb_fam, smaller_es.value)
                it.mods.append(Mod(
                    rf, side, tier, milvl, smaller_es.value, mtext, tags,
                    crafted=(smaller_es.crafted or pair_mod.crafted),
                    desecrated=(smaller_es.desecrated or pair_mod.desecrated),
                    fractured=(smaller_es.fractured or pair_mod.fractured),
                    lo=lo, hi=hi,
                ))
                break

    if rarity in ("normal", "magic", "rare"):
        it.rarity = rarity
    else:
        it.rarity = "normal" if not it.mods else ("magic" if len(it.mods) <= 2 and len(it.side("prefix")) <= 1 and len(it.side("suffix")) <= 1 else "rare")
    return it
