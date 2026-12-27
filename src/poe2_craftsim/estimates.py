"""Every number and rule this library uses that the game data does not contain.

The game files hold mod tiers, groups, tags and currency level limits. They do not hold roll weights,
Well of Souls odds or catalyst strength: those come from testing by players or from other crafting tools.
Each one is listed here once, with its source and how far to trust it, and nowhere else in the code.
Results that depend on one carry its key, and the command line prints "estimate" next to them.

Confidence: "likely" has independent support, "assumed" is the best guess with little or none.
Ordinary mod weights are community-measured too (poe2db.tw and Craft of Exile). They sit in the pool
files rather than here, and a pool that has none for a mod is marked with `hidden_weights`.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class Estimate:
    text: str        # what is assumed, in one line
    confidence: str  # "likely" | "assumed"
    source: str


# --- Well of Souls -----------------------------------------------------------
# One of the 3 choices is always a Desecrated-only mod (when one can roll); each other choice is one this often.
EXTRA_EXCLUSIVE_CHANCE = 0.08
# Desecrated-only mods and Bloodmarks have hidden weights: all count the same.
HIDDEN_WEIGHT = 1.0
# Chance that a bone without a Necromancy omen goes to the prefix side while both sides have room.
BONE_PREFIX_CHANCE = 0.5

# --- Catalysts ---------------------------------------------------------------
# Omen of Catalysing Exaltation multiplies matching weights by 1 + rate * quality.
CATALYST_BASE_QUALITY = 20
CATALYST_RATE = 0.20            # per 1% quality up to CATALYST_BASE_QUALITY
CATALYST_RATE_ABOVE = 0.12      # per 1% above it
# Quality per catalyst: round(clamp(SCALE * e^(-item level / DECAY) - OFFSET, 1, 20)); a gain of 1 is sometimes 2.
CATALYST_GAIN_SCALE = 30.0
CATALYST_GAIN_DECAY = 30.0
CATALYST_GAIN_OFFSET = 0.3
CATALYST_GAIN_MAX = 20.0
CATALYST_DOUBLE_GAIN_CHANCE = 0.2

# --- Patch 1.0.1 weight changes, applied only to mod exports older than the patch -------------
PATCH_1_0_1_RING_DAMAGE_WEIGHT = 1.5
PATCH_1_0_1_CAST_SPEED_WEIGHT = 1.25
PATCH_1_0_1_LIFE_REGEN_WEIGHT = 0.8

ESTIMATES: dict[str, Estimate] = {
    "well_split": Estimate(
        "One Well of Souls choice is always a Desecrated-only mod and each other choice is one 8% of the time.",
        "likely",
        "At least one: poe2wiki, and 563 of 563 counted ring reveals. 8%: Craft of Exile 2 beta (84.64/14.72/0.64%), "
        "which fits those reveals (480/78/5). Untested on other slots and since 1.0.",
    ),
    "hidden_weights": Estimate(
        "Mods with hidden weights (Desecrated-only, Bloodmarks and a few ordinary ones) are all equally likely.",
        "assumed",
        "poe2db.tw lists them at a placeholder weight of 1. The same ring count suggests the real ones are uneven.",
    ),
    "lord_fill": Estimate(
        "A Lord omen shows all of that Lord's mods first; if there are fewer than 3, ordinary mods fill the rest.",
        "assumed",
        "Follows from poe2wiki's 'if possible' for Omen of the Sovereign. Craft of Exile 2 guarantees only one Lord mod.",
    ),
    "bone_side": Estimate(
        "A bone without a Necromancy omen picks prefix or suffix 50/50 while both have room.",
        "assumed",
        "Craft of Exile 2 code; no published test.",
    ),
    "side_by_weight": Estimate(
        "With both sides open, a new mod is drawn from prefixes and suffixes together, by weight.",
        "likely",
        "Craft of Exile 2, stable and beta; no official statement. --side-split assumes 50/50 instead.",
    ),
    "side_split": Estimate(
        "With both sides open, a new mod is a prefix or a suffix 50/50 (--side-split).",
        "assumed",
        "One guide states it without a source; Craft of Exile 2 draws by weight.",
    ),
    "catalyst_weight": Estimate(
        "Catalysing Exaltation makes matching mods 1 + 0.2 per quality % as likely up to 20%, then + 0.12 per %.",
        "likely",
        "Craft of Exile 2 formula. x5 at 20% matches poe2wiki, credited to Prohibited Library testing in 0.4; "
        "at 40% it gives x7.4 against the wiki's x7.5; other values are untested.",
    ),
    "catalyst_gain": Estimate(
        "Quality per catalyst falls with item level: round(30 * e^(-level / 30) - 0.3), at least 1, and 1 becomes 2 for 20% of uses.",
        "assumed",
        "Craft of Exile 2 formula; it only affects how many catalysts a craft costs.",
    ),
    "patch_weights": Estimate(
        "Patch 1.0.1 weights are the 1.0 weights times 1.5 (ring damage), 1.25 (Cast Speed) or 0.8 (Life Regeneration).",
        "likely",
        "Patch notes give the direction; the factors come from poe2db.tw and Craft of Exile 2 after the patch.",
    ),
    "two_groups": Estimate(
        "A mod in two mod groups, such as Strength and Dexterity, excludes every mod in either group.",
        "likely",
        "poe2db.tw lists both groups; none of 20 rares listed for sale with such a mod also had one of its attributes.",
    ),
    "fallback_price": Estimate(
        "Some currencies have no price in the price file, so a built-in one is used.",
        "assumed",
        "Rough mid-league prices. Add the currency to the price file to replace them.",
    ),
}


# --- Prices used when the price file has none, in Exalted Orbs -----------------------------------
def _with(price: float, *names: str) -> dict[str, float]:
    return dict.fromkeys(names, price)


FALLBACK_PRICES: dict[str, float] = {
    **_with(120.0, "Divine Orb"),
    **_with(1.0, "Orb of Transmutation", "Greater Orb of Transmutation", "Perfect Orb of Transmutation"),
    **_with(1.0, "Orb of Augmentation", "Greater Orb of Augmentation", "Perfect Orb of Augmentation"),
    **_with(1.0, "Exalted Orb", "Greater Exalted Orb", "Perfect Exalted Orb", "Orb of Alchemy"),
    **_with(1.2, "Regal Orb", "Greater Regal Orb", "Perfect Regal Orb"),
    **_with(25.0, "Chaos Orb", "Greater Chaos Orb", "Perfect Chaos Orb"),
    **_with(165.0, "Orb of Annulment"),
    **_with(2000.0, "Fracturing Orb"),
    **_with(5.0, "Omen of Sinistral Alchemy", "Omen of Dextral Alchemy"),
    **_with(5.0, "Omen of Sinistral Coronation", "Omen of Dextral Coronation"),
    **_with(5.0, "Omen of Sinistral Exaltation", "Omen of Dextral Exaltation"),
    **_with(10.0, "Omen of Greater Exaltation"),
    **_with(16.0, "Omen of Catalysing Exaltation"),
    **_with(1000.0, "Omen of Sinistral Erasure", "Omen of Dextral Erasure", "Omen of Whittling"),
    **_with(1000.0, "Omen of Sinistral Annulment", "Omen of Dextral Annulment", "Omen of Light"),
    **_with(200.0, "Omen of Greater Annulment"),
    **_with(200.0, "Omen of Sinistral Crystallisation", "Omen of Dextral Crystallisation"),
    **_with(1.5, "Omen of Sinistral Necromancy", "Omen of Dextral Necromancy"),
    **_with(1.5, "Omen of the Sovereign", "Omen of the Liege", "Omen of the Blackblooded"),
    **_with(1.5, "Omen of Sovereign Necromancy", "Omen of Liege Necromancy", "Omen of Blackblooded Necromancy"),
    **_with(110.0, "Omen of Abyssal Echoes"),
    **_with(10.5, "Blazing Flux"),
    **_with(13.8, "Chilling Flux"),
    **_with(11.1, "Crackling Flux"),
    **_with(17.3, "Void Flux"),
    **_with(2.0, "Scarlet Hide", "Vermilion Gold", "Crimson Iron", "Raw Bloodstone"),
    **_with(55.0, "Incurable Hide", "Auric Gold", "Sanguine Iron"),
    **_with(450.0, "Undying Hide", "Eternal Gold", "Sovereign Iron"),
    **_with(5.0, "Sanguar Thread", "Sanguar Oil", "Sanguar Resin"),
}
_FALLBACK_BY_LOWER_NAME = {name.lower(): price for name, price in FALLBACK_PRICES.items()}
FALLBACK_BLOODVIAL_PRICE = 45.0
FALLBACK_BONE_PRICE = 195.0
FALLBACK_CATALYST_PRICE = 10.0
FALLBACK_ESSENCE_PRICE = 50.0


def fallback_price(name: str) -> float | None:
    """The built-in price of a currency, or None when there is not even a rough one."""
    price = _FALLBACK_BY_LOWER_NAME.get(name.lower())
    if price is not None:
        return price
    words = name.lower().split()
    kinds = (
        (("bloodvial", "bloodstone"), FALLBACK_BLOODVIAL_PRICE),
        (("collarbone", "jawbone", "rib", "cranium"), FALLBACK_BONE_PRICE),
        (("catalyst",), FALLBACK_CATALYST_PRICE),
        (("essence", "alloy"), FALLBACK_ESSENCE_PRICE),
    )
    return next((value for kind, value in kinds if any(k in words for k in kind)), None)


class PriceList:
    """Prices in Exalted Orbs that remember which ones had to be made up."""

    def __init__(self, prices: dict[str, float]):
        self.prices = prices
        self.missing: set[str] = set()

    def __call__(self, *names: str) -> float:
        """The price of the first of `names` that has one (an omen can have an old and a new name)."""
        for name in names:
            if name in self.prices:
                return float(self.prices[name])
        price = fallback_price(names[0])
        if price is None:
            raise KeyError(names[0])
        self.missing.add(names[0])
        return price


def divine_price(prices: dict[str, float]) -> float:
    """Exalted Orbs per Divine Orb, used to print amounts."""
    return PriceList(prices)("Divine Orb")


def explain(keys: Iterable[str], missing_prices: Iterable[str] = ()) -> list[str]:
    """Lines for the command line that say what each estimate assumes and how sure it is."""
    used = set(keys)
    missing = sorted(set(missing_prices))
    if missing:
        used.add("fallback_price")
    lines = [f"  estimate {key} ({e.confidence}): {e.text}" for key, e in ESTIMATES.items() if key in used]
    if missing:
        lines.append(f"    no price for: {', '.join(missing)}")
    return ["", "  Based on estimates, not game data (see estimates.py):", *lines] if lines else []
