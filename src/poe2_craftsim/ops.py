"""PoE 2 (1.0) crafting action engine for single crafts and batch profit funnels."""
from __future__ import annotations

import math
import random
import warnings
from typing import Any

from .estimates import BONE_PREFIX_CHANCE, HIDDEN_WEIGHT, PriceList
from .model import (
    CATALYST_TAG_MAP,
    CURRENCY_MIN_ILVL,
    GNAWED_BONE_MAX_ILVL,
    OMEN_POOL,
    REFINED_CATALYST_TAG_MAP,
    SANGUAR_ESSENCES,
    Item,
    Mod,
    Pool,
    Valuer,
    _resolve_bloodvial_rule,
    _resolve_forgemark_rule,
    catalyst_factor,
    catalyst_gain,
    classify_item_slot,
    evaluate_expr,
    is_sanguar_essence_eligible,
    mod_groups,
)
from .well import CHOICES, Well, draw_offer


class Crafter:
    def __init__(
        self,
        recipe: dict[str, Any],
        pool: Pool | dict[str, Any],
        valuer: Valuer | None,
        prices: dict[str, float],
        rng: random.Random | None = None,
    ):
        self.recipe = recipe
        self.pool = pool if isinstance(pool, Pool) else Pool(pool)
        self.valuer = valuer
        self.prices = prices
        self.price_list = PriceList(prices)
        if "lich_weight" in recipe:
            raise SystemExit("recipe: `lich_weight` is gone; the Well of Souls model is in estimates.py")
        self.rng = rng
        # Verified PoE 2 1.0 floors:
        # - Greater/Perfect Transmute & Augment: 44 / 70
        # - Greater/Perfect Regal / Exalt / Chaos: 35 / 50
        # - Ancient Bone: 40 (Gnawed Bone: max_ilvl 64)
        # Recipes can still override via greater_min_ilvl / perfect_min_ilvl / etc.
        self.gmin = int(recipe.get("greater_min_ilvl", CURRENCY_MIN_ILVL["greater"]))
        self.pmin = int(recipe.get("perfect_min_ilvl", CURRENCY_MIN_ILVL["perfect"]))
        self.gmin_magic = int(recipe.get("greater_magic_min_ilvl", CURRENCY_MIN_ILVL["greater_magic"]))
        self.pmin_magic = int(recipe.get("perfect_magic_min_ilvl", CURRENCY_MIN_ILVL["perfect_magic"]))
        self.ancient_min = int(recipe.get("ancient_min_ilvl", CURRENCY_MIN_ILVL["ancient_bone"]))
        self.estimates: set[str] = set()  # keys of estimates.ESTIMATES that decided something so far
        self.family_exemption = bool(recipe.get("family_exemption", True))
        self.side_split = bool(recipe.get("side_split", False))

    def _warn_legacy_homogenise(self, op_name: str) -> None:
        warnings.warn(
            f"{op_name}(homogenise=True): Omen of Homogenising Exaltation/Coronation was "
            "removed from PoE 2 drop pools in Patch 0.4; modeling legacy behavior only.",
            UserWarning,
            stacklevel=3,
        )

    def _r(self) -> Any:
        return self.rng if self.rng is not None else random

    def price(self, name: str, required: bool = False) -> float:
        """The price of `name`; a missing one falls back to a rough built-in price unless `required`."""
        try:
            if name in self.prices or not required:
                return self.price_list(name)
        except KeyError:
            pass
        raise SystemExit(f"no price for {name!r}; add it to the prices file or recipe 'prices'")

    def pay(self, item: Item, name: str, required: bool = False) -> None:
        item.cost += self.price(name, required)

    def _roll(self, it: Item, side: str | None = None, **options: Any) -> Mod | None:
        """Add one random mod, noting which estimates decided it."""
        self.estimates |= it.estimates()
        if side is None and it.open_side("prefix") and it.open_side("suffix"):
            self.estimates.add("side_split" if options.get("side_split") else "side_by_weight")
        return it.roll(side=side, family_exemption=self.family_exemption, rng=self.rng, **options)

    def start(self) -> Item:
        s = self.recipe["start"]
        it = Item(s["base"], int(s.get("ilvl", 82)), self.pool)
        it.cost += float(s.get("cost", 0))
        it.quality = float(s.get("quality", 0))
        it.quality_tag = s.get("quality_tag")
        it.corrupted = bool(s.get("corrupted", False))
        for spec in s.get("mods", []):
            self.add_specified(it, spec)
        it.rarity = s.get(
            "rarity",
            "normal" if not it.mods else ("magic" if len(it.mods) <= 2 else "rare"),
        )
        return it

    def add_specified(self, it: Item, spec: dict[str, Any]) -> None:
        side, fam = self.pool.find_family(spec["family"])
        allowed_tiers = spec.get("tiers")
        tiers = [
            t for t in fam["tiers"]
            if (allowed_tiers is None or t[0] in allowed_tiers) and t[1] <= it.ilvl
        ]
        if not tiers:
            raise SystemExit(f"no tiers for {spec}")
        r = self._r()
        t = r.choice(tiers) if spec.get("uniform") else r.choices(tiers, [x[4] or 1 for x in tiers])[0]
        val = int(spec.get("value", r.randint(t[2], t[3])))
        it.mods.append(Mod(
            fam["family"], side, t[0], t[1], val, fam["text"], fam.get("tags", []),
            fractured=bool(spec.get("fractured", False)),
            crafted=bool(spec.get("crafted", False)),
            desecrated=bool(spec.get("desecrated", False)),
            lo=t[2], hi=t[3],
        ))

    def _grade_min_ilvl(self, grade: str | None, *, magic: bool = False) -> int:
        if grade in ("greater_magic", "greater_transmute", "greater_augment"):
            return self.gmin_magic
        if grade in ("perfect_magic", "perfect_transmute", "perfect_augment"):
            return self.pmin_magic
        if grade == "greater":
            return self.gmin_magic if magic else self.gmin
        if grade == "perfect":
            return self.pmin_magic if magic else self.pmin
        return 0

    # --- Basic & Currency Ops ------------------------------------------------
    def op_transmute(self, it: Item, st: dict[str, Any]) -> bool:
        if it.corrupted or it.rarity != "normal":
            return False
        grade = st.get("grade")
        mi = self._grade_min_ilvl(grade, magic=True)
        if mi > 0 and it.ilvl < mi:
            return False
        name = {
            "greater": "Greater Orb of Transmutation",
            "greater_magic": "Greater Orb of Transmutation",
            "greater_transmute": "Greater Orb of Transmutation",
            "perfect": "Perfect Orb of Transmutation",
            "perfect_magic": "Perfect Orb of Transmutation",
            "perfect_transmute": "Perfect Orb of Transmutation",
        }.get(grade, "Orb of Transmutation")
        self.pay(it, name)
        it.rarity = "magic"
        self._roll(
            it,
            min_ilvl=mi,
            side_split=bool(st.get("side_split", self.side_split)),
        )
        return True

    def op_alchemy(self, it: Item, st: dict[str, Any]) -> bool:
        """Patch 0.5 Orb of Alchemy: upgrades Normal or wipes Magic -> 4-mod Rare.

        Supports optional `side` ("prefix" = Omen of Sinistral Alchemy max prefixes,
        "suffix" = Omen of Dextral Alchemy max suffixes).
        """
        if it.corrupted or it.rarity not in ("normal", "magic"):
            return False
        side = st.get("side")
        self.pay(it, "Orb of Alchemy")
        if side == "prefix":
            self.pay(it, "Omen of Sinistral Alchemy")
        elif side == "suffix":
            self.pay(it, "Omen of Dextral Alchemy")

        # Patch 0.5 Magic -> Rare wipes existing non-fractured mods before reforging
        if it.rarity == "magic":
            it.mods = [m for m in it.mods if m.fractured]
        it.rarity = "rare"

        mp, ms = it.max_affixes("rare")
        target_total = min(int(st.get("mods", 4)), mp + ms)
        side_split = bool(st.get("side_split", self.side_split))

        if side in ("prefix", "suffix"):
            max_s_slots = mp if side == "prefix" else ms
            while len(it.side(side)) < max_s_slots and it.nmods() < target_total:
                if self._roll(it, side=side) is None:
                    break

        while it.nmods() < target_total:
            m = self._roll(
            it,
                side_split=side_split,
            )
            if m is None:
                break
        return True

    def op_augment(self, it: Item, st: dict[str, Any]) -> bool:
        if it.corrupted or it.rarity != "magic" or it.nmods() >= 2:
            return False
        grade = st.get("grade")
        mi = self._grade_min_ilvl(grade, magic=True)
        if mi > 0 and it.ilvl < mi:
            return False
        name = {
            "greater": "Greater Orb of Augmentation",
            "greater_magic": "Greater Orb of Augmentation",
            "greater_augment": "Greater Orb of Augmentation",
            "perfect": "Perfect Orb of Augmentation",
            "perfect_magic": "Perfect Orb of Augmentation",
            "perfect_augment": "Perfect Orb of Augmentation",
        }.get(grade, "Orb of Augmentation")
        self.pay(it, name)
        self._roll(
            it,
            min_ilvl=mi,
            side_split=bool(st.get("side_split", self.side_split)),
        )
        return True

    def op_regal(self, it: Item, st: dict[str, Any]) -> bool:
        if it.corrupted or it.rarity != "magic":
            return False
        grade = st.get("grade")
        mi = self._grade_min_ilvl(grade)
        if mi > 0 and it.ilvl < mi:
            return False
        side = st.get("side")
        homog = bool(st.get("homogenise", False))
        if homog:
            self._warn_legacy_homogenise("op_regal")
        name = {
            "greater": "Greater Regal Orb",
            "perfect": "Perfect Regal Orb",
        }.get(grade, "Regal Orb")
        self.pay(it, name)
        if side:
            omen = "Omen of Sinistral Coronation" if side == "prefix" else "Omen of Dextral Coronation"
            self.pay(it, omen)
        it.rarity = "rare"
        self._roll(
            it,
            side=side,
            min_ilvl=mi,
            homogenise=homog,
            side_split=bool(st.get("side_split", self.side_split)),
        )
        return True

    def op_exalt(self, it: Item, st: dict[str, Any], grade: str | None = None, force_catalyse: bool = False) -> bool:
        """Unified Exalt supporting grade (normal/greater/perfect), side (Sinistral/Dextral),
        Omen of Catalysing Exaltation (`catalyse=True`), Omen of Greater Exaltation (`double=True`),
        and `homogenise=True`."""
        grade = grade or st.get("grade")
        if it.corrupted or it.rarity != "rare":
            return False
        mi = self._grade_min_ilvl(grade)
        if mi > 0 and it.ilvl < mi:
            return False
        mp, ms = it.max_affixes()
        if it.nmods() >= mp + ms:
            return False
        side = st.get("side")
        if side and not it.open_side(side):
            return False

        catalyse = force_catalyse or bool(st.get("catalyse", False))
        if catalyse and (it.quality <= 0 or not it.quality_tag):
            return False

        double = bool(st.get("double", False))
        count = 2 if double else 1
        if side and it.open_slots(side) < count:
            count = it.open_slots(side)
        elif not side and (mp + ms - it.nmods()) < count:
            count = mp + ms - it.nmods()
        if count <= 0:
            return False

        name = {
            "greater": "Greater Exalted Orb",
            "perfect": "Perfect Exalted Orb",
        }.get(grade, "Exalted Orb")
        mi = self._grade_min_ilvl(grade)

        self.pay(it, name)
        if side:
            # In PoE 2: Sinistral = Prefix, Dextral = Suffix
            # (Keep backward-compatible pricing lookup for both omens)
            omen = "Omen of Sinistral Exaltation" if side == "prefix" else "Omen of Dextral Exaltation"
            self.pay(it, omen)
        if double:
            self.pay(it, "Omen of Greater Exaltation")

        bias_tag = None
        bias = 1.0
        if catalyse:
            self.pay(it, "Omen of Catalysing Exaltation")
            bias_tag = it.quality_tag
            if "bias" in st:
                bias = max(1.0, float(st["bias"]) * (it.quality / 20.0))
            elif "cat_exalt_bias" in self.recipe:
                bias = max(1.0, float(self.recipe["cat_exalt_bias"]) * (it.quality / 20.0))
            else:
                bias = catalyst_factor(it.quality)
                self.estimates.add("catalyst_weight")

        homog = bool(st.get("homogenise", False))
        if homog:
            self._warn_legacy_homogenise("op_exalt")
        side_split = bool(st.get("side_split", self.side_split))
        added_any = False
        for _ in range(count):
            m = self._roll(
            it,
                side=side,
                min_ilvl=mi,
                bias_tag=bias_tag,
                bias=bias,
                homogenise=homog,
                side_split=side_split,
            )
            if m is not None:
                added_any = True

        if added_any and catalyse:
            it.quality = 0
            it.quality_tag = None
        return added_any

    def op_greater_exalt(self, it: Item, st: dict[str, Any]) -> bool:
        return self.op_exalt(it, st, grade="greater")

    def op_perfect_exalt(self, it: Item, st: dict[str, Any]) -> bool:
        return self.op_exalt(it, st, grade="perfect")

    def op_cat_exalt(self, it: Item, st: dict[str, Any]) -> bool:
        """Omen of Catalysing Exaltation (now supports `grade` and `side`!)."""
        return self.op_exalt(it, st, grade=st.get("grade"), force_catalyse=True)

    def op_chaos(self, it: Item, st: dict[str, Any]) -> bool:
        """Chaos Orb (normal/greater/perfect), with optional `side` (Sinistral/Dextral Erasure)
        and `whittle=True` (Omen of Whittling removes lowest required-ilvl mod)."""
        if it.corrupted or it.rarity != "rare" or not it.mods:
            return False
        grade = st.get("grade")
        mi = self._grade_min_ilvl(grade)
        if mi > 0 and it.ilvl < mi:
            return False
        omen_str = st.get("omen") or ""
        side = st.get("side")
        if not side:
            if "Sinistral" in omen_str:
                side = "prefix"
            elif "Dextral" in omen_str:
                side = "suffix"
        whittle = bool(st.get("whittle", False))

        pool = [m for m in it.mods if not m.fractured]
        if side:
            pool = [m for m in pool if m.side == side]
        if not pool:
            return False

        name = {
            "greater": "Greater Chaos Orb",
            "perfect": "Perfect Chaos Orb",
        }.get(grade, "Chaos Orb")
        self.pay(it, name)
        if side:
            omen = "Omen of Sinistral Erasure" if side == "prefix" else "Omen of Dextral Erasure"
            self.pay(it, omen)
        if whittle:
            self.pay(it, "Omen of Whittling")
            low = min(1 if m.unrevealed else m.ilvl for m in pool)
            pool = [m for m in pool if (1 if m.unrevealed else m.ilvl) == low]

        gone = self._r().choice(pool)
        it.remove(gone)
        self._roll(
            it,
            min_ilvl=mi,
            side_split=bool(st.get("side_split", self.side_split)),
        )
        return True

    def op_annul(self, it: Item, st: dict[str, Any]) -> bool:
        """Orb of Annulment with optional `side` (Sinistral/Dextral Annulment),
        `desecrated_only=True` (Omen of Light), and `count=2` (Greater Annulment)."""
        if it.corrupted:
            return False
        omen_str = st.get("omen") or ""
        side = st.get("side")
        if not side:
            if "Sinistral" in omen_str:
                side = "prefix"
            elif "Dextral" in omen_str:
                side = "suffix"
        desecrated_only = bool(st.get("desecrated_only", False) or omen_str == "Omen of Light")
        count = int(st.get("count", 1))

        pool = [m for m in it.mods if not m.fractured]
        if side:
            pool = [m for m in pool if m.side == side]
        if desecrated_only:
            pool = [m for m in pool if m.desecrated]
        if not pool:
            return False

        self.pay(it, "Orb of Annulment")
        if side:
            omen = "Omen of Sinistral Annulment" if side == "prefix" else "Omen of Dextral Annulment"
            self.pay(it, omen)
        if desecrated_only:
            self.pay(it, "Omen of Light")
        if count >= 2:
            self.pay(it, "Omen of Greater Annulment")

        for _ in range(min(count, len(pool))):
            gone = self._r().choice(pool)
            it.remove(gone)
            pool.remove(gone)
        return True

    def op_whittle(self, it: Item, st: dict[str, Any]) -> bool:
        """Omen of Whittling.

        In PoE 2, Omen of Whittling pairs with a Chaos Orb (removes lowest-ilvl
        mod and rolls a new mod). Set `"mode": "annul"` only if you need the
        legacy annul-only behavior.
        """
        if st.get("mode") == "annul":
            if it.corrupted:
                return False
            pool = [m for m in it.mods if not m.fractured]
            if not pool:
                return False
            self.pay(it, "Orb of Annulment")
            self.pay(it, "Omen of Whittling")
            low = min(1 if m.unrevealed else m.ilvl for m in pool)
            it.remove(self._r().choice([m for m in pool if (1 if m.unrevealed else m.ilvl) == low]))
            return True
        st2 = dict(st)
        st2["whittle"] = True
        return self.op_chaos(it, st2)

    def op_essence(self, it: Item, st: dict[str, Any]) -> bool:
        """Essences & Alloys (PoE 2 1.0 / 1.0.1).

        - ALL Essences (Lesser, Normal, Greater, Perfect, Corrupted, Sanguar) & Alloys
          stamp ``crafted=True`` (``{ Crafted }``) and consume the 1/1 Crafted mod cap.
        - Lesser / Normal / Greater: upgrades Normal->Magic or Magic->Rare,
          adding the guaranteed ``crafted=True`` mod (no conflict, open slot required).
        - Perfect / Corrupted / Sanguar / Alloy (``replaces=True``): on Rare items,
          removes one non-fractured mod (respecting ``side`` via Sinistral/Dextral
          Crystallisation, or freeing the target affix if full) and adds the
          guaranteed ``crafted=True`` mod (max 1 crafted mod per item).
        """
        if it.corrupted:
            return False
        name = st["name"]
        e = self.pool.essences.get(name)
        if not e:
            raise SystemExit(f"essence {name!r} not in pool file")

        # Enforce 1.0.1 Sanguar / Bloodbound Essence weapon-class eligibility when base is classifiable.
        if name in SANGUAR_ESSENCES:
            base_hint = it.base or st.get("slot") or self.pool.raw.get("slot") or ""
            if classify_item_slot(base_hint) is not None and not is_sanguar_essence_eligible(name, base_hint):
                return False

        corrupted_essences = (
            "Essence of Hysteria",
            "Essence of Horror",
            "Essence of Delirium",
            "Essence of Insanity",
            "Essence of the Abyss",
            *SANGUAR_ESSENCES.keys(),
        )
        replaces = (
            bool(e.get("replaces", False))
            or name.startswith(("Perfect Essence", "Essence of the Breach"))
            or name in corrupted_essences
            or "Alloy" in name
        )
        fractures_self = bool(e.get("fractured", False)) or name == "Essence of the Breach"
        if fractures_self and it.has_fractured():
            return False

        target_side = e["side"]
        outcomes = list(e.get("outcomes") or [e["family"]])

        def _resolve_essence_meta(fam_name: str) -> tuple[str, list[str]]:
            try:
                _, fam = self.pool.find_family(fam_name)
                own = {} if len(outcomes) > 1 else e  # with several outcomes, its text names them all
                return own.get("text", fam["text"]), list(own.get("tags", fam.get("tags", [])))
            except KeyError:
                return e.get("text", f"{fam_name} #"), list(e.get("tags", list(self.pool.family_tags(fam_name))))

        if not replaces:
            if it.rarity == "rare" or it.has_crafted():
                return False
            avail_outcomes = [fn for fn in outcomes if fn not in it.excluded_families()]
            if not avail_outcomes:
                return False
            next_rarity = "magic" if it.rarity == "normal" else "rare"
            mp, ms = it.max_affixes(next_rarity)
            cap = mp if target_side == "prefix" else ms
            if len(it.side(target_side)) >= cap:
                return False
            fam_name = self._r().choice(avail_outcomes)
            self.pay(it, name, required=True)
            text, tags = _resolve_essence_meta(fam_name)
            val = self._r().randint(e["lo"], e["hi"])
            it.mods.append(Mod(
                fam_name, target_side, 0, e["ilvl"], val, text, tags,
                crafted=True,
                fractured=fractures_self,
                lo=e["lo"], hi=e["hi"],
                max_quality_bonus=int(e.get("max_quality_bonus", 0)),
            ))
            it.rarity = next_rarity
            return True

        # Perfect / Corrupted / Sanguar Essence / Alloy (Rare swap)
        if it.rarity != "rare" or it.has_crafted():
            return False
        omen_str = st.get("omen") or ""
        explicit_side = st.get("remove_side") or st.get("side")
        if not explicit_side:
            if "Sinistral" in omen_str:
                explicit_side = "prefix"
            elif "Dextral" in omen_str:
                explicit_side = "suffix"
        remove_side = explicit_side
        if remove_side is None and not it.open_side(target_side):
            remove_side = target_side
        if not it.open_side(target_side) and remove_side != target_side:
            return False
        rem_pool = [m for m in it.mods if not m.fractured and (remove_side is None or m.side == remove_side)]
        if not rem_pool:
            return False

        # Pre-check that at least one outcome family is legal before charging currency or mutating the item.
        have_fams = it.excluded_families()
        if all(fn in have_fams for fn in outcomes):
            # Only legal if removing one of the matching families (or a mod-group sibling) frees it
            matching_rem = [m for m in rem_pool if m.family in self.pool.excluded_by(set(outcomes))]
            if not matching_rem:
                return False

        self.pay(it, name, required=True)
        if explicit_side:
            omen = "Omen of Sinistral Crystallisation" if explicit_side == "prefix" else "Omen of Dextral Crystallisation"
            self.pay(it, omen)

        gone = self._r().choice(rem_pool)
        it.remove(gone)
        avail_outcomes = [fn for fn in outcomes if fn not in it.excluded_families()]
        if not avail_outcomes or not it.open_side(target_side):
            it.mods.append(gone)
            return False

        fam_name = self._r().choice(avail_outcomes)
        text, tags = _resolve_essence_meta(fam_name)
        val = self._r().randint(e["lo"], e["hi"])
        it.mods.append(Mod(
            fam_name, target_side, 0, e["ilvl"], val, text, tags,
            crafted=True,
            fractured=fractures_self,
            lo=e["lo"], hi=e["hi"],
            max_quality_bonus=int(e.get("max_quality_bonus", 0)),
        ))
        return True

    def op_desecrate(self, it: Item, st: dict[str, Any]) -> bool:
        """Abyssal Bone + Well of Souls reveal (+ Abyssal Echoes + optional Omen of Light retry loop).

        Options:
        - `bone`: Gnawed (item ilvl <= 64) / Preserved / Ancient Rib, Collarbone, or Jawbone
          (Ancient applies min_ilvl=40 with Family Retention and requires item ilvl >= 40)
        - `side`: "prefix" | "suffix" (automatically inferred from `omen` when Sinistral/Dextral Necromancy is set)
        - `omen`: e.g. `"Omen of Sinistral Necromancy"` / `"Omen of Dextral Necromancy"`; works cleanly on
          a full `3/3` target side even when the opposite side has `< 3` mods (e.g. `3P/0S`, `3P/2S`),
          removing 1 random unfractured mod on the target side and adding a Desecrated mod on that side
        - `pool` / `pool_omen`: "ulaman" | "amanamu" | "kurgal" / the Lord omen: that Lord's mods are offered first
        - `prefer`: list of family names OR `{"family": ..., "max_tier": ...}` dicts in priority order
        - `echoes`: max Omen of Abyssal Echoes rerolls per bone (default 0)
        - `light_retries`: max `Omen of Light + Annul` retries if reveal fails `accept` / `prefer` (default 0)
        - `accept`: optional feature expression (e.g. `"t2flats >= 3"`) determining when a reveal is good enough
          to stop `light_retries` (defaults to matching any item in `prefer`)
        - `unrevealed_only`: if True, leaves a veiled/unrevealed Desecrated modifier slot

        `well.Well` decides what the reveal offers.
        """
        if it.corrupted or it.rarity != "rare" or it.has_desecrated():
            return False
        if st.get("include_normal") is False or "lich_weight" in st:
            raise SystemExit("desecrate: `include_normal: false` and `lich_weight` are gone; the Well of Souls model is in estimates.py")

        bone = st.get("bone", "Preserved Collarbone")
        kind = bone.split()[-1]
        if "Gnawed" in bone and it.ilvl > GNAWED_BONE_MAX_ILVL:
            return False
        min_ilvl = self.ancient_min if "Ancient" in bone else int(st.get("min_ilvl", 0))
        if min_ilvl > 0 and it.ilvl < min_ilvl:
            return False
        lord = st.get("pool") or OMEN_POOL.get(st.get("pool_omen", ""))
        # AbyssBenchTicketTypes.datc64: Lord omens do not work with Gnawed bones, Ribs or Craniums.
        if (lord or st.get("pool_omen")) and ("Gnawed" in bone or kind in ("Rib", "Cranium")):
            return False

        omen = st.get("omen") or ""
        side = st.get("side") or self._necromancy_side(it, omen)
        removed = self._make_room_for_bone(it, side, omen, st.get("allow_full"))
        if not it.open_side(side):
            return False

        if st.get("unrevealed_only", False):
            self.pay(it, bone, required=True)
            if omen:
                self.pay(it, omen)
            pool_omen = st.get("pool_omen")
            if pool_omen:
                self.pay(it, pool_omen)
            v_tags: list[str] = []
            if lord:
                v_tags.append(f"lord:{lord}")
            if pool_omen:
                v_tags.append(f"pool_omen:{pool_omen}")
            if min_ilvl > 0:
                v_tags.append(f"min_ilvl:{min_ilvl}")
            it.mods.append(Mod(
                "__unrevealed__", side, 0, 1, 0, "Unrevealed Desecrated Modifier",
                tags=v_tags,
                desecrated=True, unrevealed=True,
            ))
            return True

        # Omen of Light removes only the Desecrated mod again, so every attempt sees the same offer odds.
        well = Well(it, side, lord, min_ilvl, self.family_exemption)
        if not well:
            if removed is not None:
                it.mods.append(removed)
            return False
        self.estimates |= well.estimates() | it.estimates(well=True)

        prefer, accept = st.get("prefer", []), st.get("accept")
        echoes, light_retries = int(st.get("echoes", 0)), int(st.get("light_retries", 0))
        other_side = "suffix" if side == "prefix" else "prefix"
        is_side_necro = ("Sinistral Necromancy" in omen) or ("Dextral Necromancy" in omen)
        for attempt in range(light_retries + 1):
            self.pay(it, bone, required=True)
            if omen and (attempt == 0 or not (is_side_necro and not it.open_side(other_side))):
                self.pay(it, omen)
            if st.get("pool_omen"):
                self.pay(it, st["pool_omen"])
            pick, preferred = self._reveal(it, well, prefer, echoes)
            mod = Mod(
                pick["family"], side, pick["tier"],
                int(st.get("mod_ilvl", pick["ilvl"])),
                self._r().randint(pick["lo"], pick["hi"]), pick["text"], pick["tags"],
                desecrated=True, lo=pick["lo"], hi=pick["hi"],
            )
            it.mods.append(mod)
            if (evaluate_expr(accept, it.features()) if accept else preferred) or attempt == light_retries:
                break
            self.pay(it, "Omen of Light")
            self.pay(it, "Orb of Annulment")
            it.remove(mod)
        return True

    def op_reveal_desecrate(self, it: Item, st: dict[str, Any]) -> bool:
        """Open a pending unrevealed Desecrated modifier (`__unrevealed__`) at the Well of Souls.

        Preserves any Lord omen (`pool_omen` / `lord`) and `min_ilvl` recorded on the pending veil
        when `op_desecrate(unrevealed_only=True)` was applied.
        """
        if it.corrupted:
            return False
        mark = next(
            (m for m in it.mods if m.family == "__unrevealed__" and m.desecrated and m.unrevealed),
            None,
        )
        if mark is None:
            return False
        side = mark.side
        stored_lord = next((t.split(":", 1)[1] for t in mark.tags if t.startswith("lord:")), None)
        stored_pool_omen = next((t.split(":", 1)[1] for t in mark.tags if t.startswith("pool_omen:")), None)
        stored_min_ilvl = next(
            (int(t.split(":", 1)[1]) for t in mark.tags if t.startswith("min_ilvl:")),
            0,
        )
        lord = (
            st.get("pool")
            or OMEN_POOL.get(st.get("pool_omen", ""))
            or stored_lord
            or (OMEN_POOL.get(stored_pool_omen) if stored_pool_omen else None)
        )
        min_ilvl = int(st["min_ilvl"]) if "min_ilvl" in st else stored_min_ilvl

        it.remove(mark)
        well = Well(it, side, lord, min_ilvl, self.family_exemption)
        if not well:
            it.mods.append(mark)
            return False
        self.estimates |= well.estimates() | it.estimates(well=True)

        prefer = st.get("prefer", [])
        echoes = int(st.get("echoes", 0))
        pick, _ = self._reveal(it, well, prefer, echoes)
        it.mods.append(Mod(
            pick["family"], side, pick["tier"],
            int(st.get("mod_ilvl", pick["ilvl"])),
            self._r().randint(pick["lo"], pick["hi"]), pick["text"], pick["tags"],
            desecrated=True, lo=pick["lo"], hi=pick["hi"],
        ))
        return True

    def _necromancy_side(self, it: Item, omen: str) -> str:
        """The side a bone adds to: the omen's, else the only open one, else random."""
        if "Sinistral Necromancy" in omen:
            return "prefix"
        if "Dextral Necromancy" in omen:
            return "suffix"
        open_sides = [s for s in ("prefix", "suffix") if it.open_side(s)]
        if len(open_sides) == 1:
            return open_sides[0]
        self.estimates.add("bone_side")
        return self._r().choices(("prefix", "suffix"), (BONE_PREFIX_CHANCE, 1 - BONE_PREFIX_CHANCE))[0]

    def _make_room_for_bone(self, it: Item, side: str, omen: str, allow_full: bool | None) -> Mod | None:
        """On a full side, a matching Necromancy omen (or `allow_full`) removes one random unfractured, revealed mod."""
        if it.open_side(side):
            return None
        if allow_full is None:
            allow_full = ("Sinistral" if side == "prefix" else "Dextral") + " Necromancy" in omen
        removable = [m for m in it.side(side) if not m.fractured and not m.unrevealed]
        if not allow_full or not removable:
            return None
        gone = self._r().choice(removable)
        it.remove(gone)
        return gone

    def _find_preferred(self, offer: list[dict[str, Any]], prefer: list[Any]) -> dict[str, Any] | None:
        for wish in prefer:
            family, max_tier = (wish.get("family"), wish.get("max_tier")) if isinstance(wish, dict) else (wish, None)
            matches = [o for o in offer if o["family"] == family and (max_tier is None or o["tier"] <= max_tier)]
            if matches:
                return min(matches, key=lambda o: (o["tier"] if o["tier"] > 0 else 99, -o["hi"]))
        return None

    def _pick_from_offer(self, offer: list[dict[str, Any]], prefer: list[Any]) -> tuple[dict[str, Any], bool]:
        best = self._find_preferred(offer, prefer)
        if best is not None:
            return best, True
        return self._r().choice(offer), False

    def _reveal(self, it: Item, well: Well, prefer: list[Any], echoes: int) -> tuple[dict[str, Any], bool]:
        """Open the Well of Souls and take one mod; returns it and whether it was a preferred one.

        In PoE 2 1.0.1 at most 1 `Omen of Abyssal Echoes` reroll is permitted per reveal, and it
        must be active before opening so it is spent even when no reroll is needed.
        """
        echoes = min(max(int(echoes), 0), 1)
        if echoes > 0:
            self.pay(it, "Omen of Abyssal Echoes")
        offer: list[dict[str, Any]] = []
        for _ in range(echoes + 1):
            offer = well.draw(self.rng)
            best = self._find_preferred(offer, prefer)
            if best is not None:
                return best, True
        return self._r().choice(offer), False

    def op_catalyst(self, it: Item, st: dict[str, Any]) -> bool:
        """Apply Catalysts using exact Craft-of-Exile ilvl quality gain (or explicit `per_use`).

        Enforces PoE 2 1.0.1 slot separation:
        - `REFINED_CATALYST_TAG_MAP` (`Refined ... Catalyst`): Jewels ONLY.
        - `CATALYST_TAG_MAP` (standard Breach Catalysts): Rings & Amulets ONLY.
        """
        if it.corrupted:
            return False
        name = st["name"]
        slot = (
            classify_item_slot(it.base)
            or classify_item_slot(st.get("slot"))
            or classify_item_slot(self.pool.raw.get("slot"))
        )
        is_refined = name in REFINED_CATALYST_TAG_MAP or name.lower().startswith("refined ")
        if is_refined:
            if slot != "jewel":
                return False
            tag = st.get("tag") or REFINED_CATALYST_TAG_MAP.get(name)
        else:
            if slot not in ("ring", "amulet"):
                return False
            tag = st.get("tag") or CATALYST_TAG_MAP.get(name)
        if not tag:
            raise SystemExit(f"catalyst step needs 'tag' for {name!r}")
        if it.quality_tag and it.quality_tag != tag:
            it.quality = 0
        it.quality_tag = tag

        target_q = float(st.get("target", it.max_quality))
        target_q = min(target_q, float(it.max_quality))
        until_cap = bool(st.get("until_cap", "uses" not in st))
        max_uses = int(st.get("uses", max(60, int(math.ceil(target_q))) if until_cap else 1))
        per_override = st.get("per_use", self.recipe.get("catalyst_per_use"))

        applied = False
        for _ in range(max_uses):
            if it.quality >= target_q - 1e-9:
                break
            self.pay(it, name, required=True)
            if per_override is None:
                self.estimates.add("catalyst_gain")
                gain = float(catalyst_gain(it.ilvl, self.rng))
            else:
                gain = float(per_override)
            it.quality = min(float(it.max_quality), it.quality + gain)
            applied = True
        return applied

    def op_fracture(self, it: Item, st: dict[str, Any]) -> bool:
        """PoE 2 1.0.1 Fracturing Orb: requires uncorrupted, non-fractured Rare with
        >= 4 fracturable (non-desecrated, non-forgemark-veiled, non-unrevealed) explicit mods.
        Desecrated and unrevealed Forgemark/Bloodmark modifiers cannot be fractured and do not
        count toward the 4-mod gate. Strictly blocked on Jewels.

        On an unfractured Rare holding K >= 1 unrevealed Forgemark/Bloodmark mods:
        - If >= 4 other fracturable explicit mods exist (e.g. 6-mod item with 2 unrevealed Hides
          -> 4 fracturable mods), Fracturing Orb is legal and selects uniformly across ONLY those
          revealed fracturable mods; a subsequent Reforging Bench Reveal (`op_reveal_forgemark`)
          still reveals and fractures the pending Forgemark(s) too (yielding 2-3+ Fractured mods).
        - If < 4 fracturable explicit mods exist (e.g. 4-mod item with 1 unrevealed Hide -> 3
          fracturable mods), Fracturing Orb is blocked.
        """
        if it.corrupted or it.rarity != "rare" or it.has_fractured():
            return False
        slot = (
            classify_item_slot(it.base)
            or classify_item_slot(st.get("slot"))
            or classify_item_slot(self.pool.raw.get("slot"))
        )
        if slot == "jewel":
            return False
        cands = [
            m for m in it.mods
            if not m.fractured
            and not m.desecrated
            and not m.unrevealed
            and m.family not in ("__forgemark__", "__sanguar_upgrade__", "__bloodmark__")
        ]
        if len(cands) < 4:
            return False
        self.pay(it, "Fracturing Orb")
        chosen = self._r().choice(cands)
        chosen.fractured = True
        return True

    def op_divine(self, it: Item, st: dict[str, Any]) -> bool:
        """Divine Orb: rerolls the values of every mod that is not Fractured or unrevealed.

        Per PoE 2 1.0.1 `Mods.datc64` + `stat_descriptions.csd`, when a modifier binds an
        identity-selecting enum/index stat to a rollable interval (`identity_pool` of length >= 2,
        such as Mageblood's `local_unique_mages_legacy_1..4 [1..=14]`, Pale Sovereign's Demand
        Affinities, Controlled Metamorphosis ring radius, or Timeless Jewel leaders), a Divine Orb
        rerolls the discrete identity selection itself alongside any scalar numeric rolls.
        """
        mods = [m for m in it.mods if not m.unrevealed and not m.fractured]
        if it.corrupted or not mods:
            return False
        self.pay(it, "Divine Orb")
        r = self._r()
        for m in mods:
            if len(m.identity_pool) >= 2:
                idx = r.randrange(len(m.identity_pool))
                chosen = m.identity_pool[idx]
                m.value = idx + 1
                m.family = chosen
                m.text = chosen
            elif m.hi > m.lo:
                m.value = r.randint(m.lo, m.hi)
        return True

    # --- Control Flow & Funnel Telemetry -------------------------------------
    def op_gate(self, it: Item, st: dict[str, Any]) -> Any:
        """Named funnel gate (e.g. Gate #1 Suffix / Gate #2 Prefix).

        Checks `pass_when`:
        - If True: marks `it.stage_reached = name` and continues.
        - If False: stops immediately, tagging `exit_reason = "mid"` if `mid_when`
          is True else `"brick"`.
        """
        name = st.get("name", "gate")
        feats = it.features()
        if evaluate_expr(st["pass_when"], feats):
            it.stage_reached = name
            return True
        mid_when = st.get("mid_when")
        if mid_when and evaluate_expr(mid_when, feats):
            it.exit_reason = f"{name}:mid"
        else:
            it.exit_reason = f"{name}:brick"
        return "STOP"

    def op_flux(self, it: Item, st: dict[str, Any]) -> bool:
        """PoE 2 1.0 Resistance Flux (`Blazing`, `Chilling`, `Crackling`, `Void Flux`).

        Swaps one non-fractured explicit resistance modifier into the target resistance
        family at an equivalent tier, failing cleanly if the target resistance already
        exists on the item or no eligible source resistance is present.
        """
        flux_map = {
            "Blazing Flux": ("fire_res", {"cold_res", "ltng_res"}),
            "Chilling Flux": ("cold_res", {"fire_res", "ltng_res"}),
            "Crackling Flux": ("ltng_res", {"fire_res", "cold_res"}),
            "Void Flux": ("chaos_res", {"fire_res", "cold_res", "ltng_res"}),
        }
        if it.corrupted:
            return False
        name = st.get("name") or st.get("flux")
        if name not in flux_map:
            raise SystemExit(f"unknown flux {name!r}; expected one of {sorted(flux_map)}")
        target_fam, source_fams = flux_map[name]
        if target_fam in it.families():
            return False

        from_fam = st.get("from_family")
        eligible = [
            m for m in it.mods
            if not m.fractured
            and not m.crafted
            and not m.unrevealed
            and m.family in source_fams
            and (from_fam is None or m.family == from_fam)
        ]
        if not eligible:
            return False

        try:
            target_side, fam_obj = self.pool.find_family(target_fam)
        except KeyError:
            return False
        all_target_tiers = sorted(fam_obj["tiers"], key=lambda t: t[0])
        if not all_target_tiers:
            return False
        # Respect item.ilvl cap (only roll tiers with ilvl <= it.ilvl; fallback to lowest tier if ilvl is very low).
        target_tiers = [t for t in all_target_tiers if t[1] <= it.ilvl] or [all_target_tiers[-1]]

        self.pay(it, name)

        chosen = self._r().choice(eligible)
        # Preserve exact tier conversion from Expedition2ElementalModConversions.datc64:
        # 8-tier Ele Res -> 6-tier Chaos Res maps T8->T6, T7->T5, T6->T4, T5->T3, T4->T3, T3->T2, T2->T2, T1->T1.
        _ELE8_TO_CHAOS6 = {8: 6, 7: 5, 6: 4, 5: 3, 4: 3, 3: 2, 2: 2, 1: 1}
        try:
            _, src_fam_obj = self.pool.find_family(chosen.family)
            src_tiers = sorted(src_fam_obj["tiers"], key=lambda t: t[0])
            if chosen.tier > 0:
                src_tier_num = chosen.tier
                src_idx = next((i for i, t in enumerate(src_tiers) if t[0] == chosen.tier), len(src_tiers) - 1)
            else:
                src_idx = min(
                    range(len(src_tiers)),
                    key=lambda i: 0.0 if src_tiers[i][2] <= chosen.value <= src_tiers[i][3] else abs((src_tiers[i][2] + src_tiers[i][3]) / 2.0 - chosen.value),
                )
                src_tier_num = src_tiers[src_idx][0]
            if target_fam == "chaos_res" and len(src_tiers) == 8 and len(all_target_tiers) == 6 and src_tier_num in _ELE8_TO_CHAOS6:
                wanted_tier_num = _ELE8_TO_CHAOS6[src_tier_num]
            else:
                rel = src_idx / max(1, len(src_tiers) - 1) if len(src_tiers) > 1 else 0.0
                raw_dst_idx = min(len(all_target_tiers) - 1, max(0, int(round(rel * (len(all_target_tiers) - 1)))))
                wanted_tier_num = all_target_tiers[raw_dst_idx][0]
            dst_tier = next((t for t in target_tiers if t[0] >= wanted_tier_num), target_tiers[-1])
        except KeyError:
            dst_idx = min(len(target_tiers) - 1, max(0, max(1, chosen.tier) - 1))
            dst_tier = target_tiers[dst_idx]
        val = self._r().randint(dst_tier[2], dst_tier[3])
        it.remove(chosen)
        it.mods.append(Mod(
            target_fam,
            target_side,
            dst_tier[0],
            dst_tier[1],
            val,
            fam_obj["text"],
            fam_obj.get("tags", []),
            crafted=chosen.crafted,
            desecrated=chosen.desecrated,
            fractured=False,
            lo=dst_tier[2],
            hi=dst_tier[3],
        ))
        return True

    def op_forgemark(self, it: Item, st: dict[str, Any]) -> bool:
        """PoE 2 1.0.1 Forgemark (`Scarlet/Incurable/Undying Hide`, `Vermilion/Auric/Eternal Gold`,
        `Crimson/Sanguine/Sovereign Iron`, `Raw Bloodstone`, and Upgrading Forgemarks
        `Sanguar Thread / Oil / Resin`).

        Enforces verified ConquerorsCurrencyTypes.datc64 bounds:
        - Base Forgemarks (`Scarlet Hide` / `Vermilion Gold` / `Crimson Iron`): `item.ilvl <= 64`
        - Greater / Perfect Forgemarks: `min_ilvl = 35 / 50` (requires `item.ilvl >= min_ilvl`)
        - Sanguar Upgrading Forgemarks (`Sanguar Thread / Oil / Resin`): `item.ilvl <= 35`,
          upgrades chosen mod `+1` tier (ignoring the `ilvl 35` cap) and locks it as Fractured on Reveal
        - Slot eligibility (`Hide`: Armour/Offhands/Belts; `Gold`: Jewellery/Belts;
          `Iron`: Weapons/Quivers; `Raw Bloodstone`: Jewels)
        Cannot be applied to Corrupted or already-Fractured items. Can target revealed Desecrated
        modifiers (clearing their Desecrated tag!).
        """
        if it.corrupted or it.rarity != "rare":
            return False
        if it.has_fractured():
            return False
        name = st.get("name") or st.get("forgemark") or "Incurable Hide"
        rule = _resolve_forgemark_rule(name)
        if rule is not None:
            max_ilvl = int(rule.get("max_ilvl", 0))
            if max_ilvl > 0 and it.ilvl > max_ilvl:
                return False
            min_ilvl = int(st.get("min_ilvl", rule.get("min_ilvl", 0)))
            if min_ilvl > 0 and it.ilvl < min_ilvl:
                return False
            slot = (
                classify_item_slot(it.base)
                or classify_item_slot(st.get("slot"))
                or classify_item_slot(self.pool.raw.get("slot"))
            )
            if slot is not None and slot not in rule["slots"]:
                return False
            is_upgrading = bool(rule.get("upgrading", False))
        else:
            min_ilvl = int(st.get("min_ilvl", 35))
            if min_ilvl > 0 and it.ilvl < min_ilvl:
                return False
            is_upgrading = False

        target_fams = st.get("target_families") or ([st["target_family"]] if st.get("target_family") else None)
        keep_fams = set(st.get("keep_families") or [])
        side_filter = st.get("side")

        candidates = [
            m for m in it.mods
            if not m.fractured
            and not m.unrevealed
            and (side_filter is None or m.side == side_filter)
            and (target_fams is None or m.family in target_fams)
            and m.family not in keep_fams
        ]
        if not candidates:
            return False
        chosen = candidates[0] if target_fams else self._r().choice(candidates)
        target_side = chosen.side

        if is_upgrading:
            # Sanguar Upgrading Forgemark upgrades chosen mod +1 tier (ignoring the ilvl 35 cap).
            try:
                _, fam_obj = self.pool.find_family(chosen.family)
                tiers_asc = sorted(fam_obj["tiers"], key=lambda t: t[0])  # T1 first
                cur_idx = next((i for i, t in enumerate(tiers_asc) if t[0] == chosen.tier), None)
                if cur_idx is None or cur_idx == 0:
                    return False  # already T1 or non-tiered
                up_t = tiers_asc[cur_idx - 1]
            except KeyError:
                return False
            self.pay(it, name)
            it.remove(chosen)
            if st.get("unrevealed_only", False):
                it.mods.append(Mod(
                    "__sanguar_upgrade__",
                    target_side,
                    up_t[0],
                    up_t[1],
                    0,
                    f"Unrevealed Upgrading Forgemark ({name}:{chosen.family})",
                    tags=[chosen.family],
                    unrevealed=True,
                    lo=up_t[2],
                    hi=up_t[3],
                ))
                return True
            val = self._r().randint(up_t[2], up_t[3])
            it.mods.append(Mod(
                chosen.family, target_side, up_t[0], up_t[1], val,
                fam_obj["text"], fam_obj.get("tags", []),
                fractured=True, lo=up_t[2], hi=up_t[3],
            ))
            return True

        self.pay(it, name)
        it.remove(chosen)

        if st.get("unrevealed_only", False):
            it.mods.append(Mod(
                "__forgemark__",
                target_side,
                0,
                min_ilvl,
                0,
                f"Unrevealed Forgemark ({name})",
                unrevealed=True,
            ))
            return True

        rolled = self._roll_forgemark_choice(it, target_side, min_ilvl, st.get("prefer") or [])
        if rolled is None:
            it.mods.append(chosen)
            return False
        return True

    def _roll_forgemark_choice(
        self, it: Item, side: str, min_ilvl: int, prefer: list[Any]
    ) -> Mod | None:
        """Reveal a Forgemark at the Reforging Bench: draw up to 3 distinct mod-group options
        without replacement, select the best match for `prefer`, and lock it as Fractured."""
        self.estimates |= it.estimates()
        cands = it.candidates(side, min_ilvl=min_ilvl, family_exemption=self.family_exemption)
        if not cands:
            return None
        entries = [
            {
                "family": fam["family"],
                "group": fam.get("group") or fam["family"],
                "side": side,
                "tier": t[0],
                "ilvl": t[1],
                "lo": t[2],
                "hi": t[3],
                "text": fam["text"],
                "tags": list(fam.get("tags", [])),
                "weight": float(w),
            }
            for fam, t, w in cands
        ]
        offer = draw_offer(entries, k=CHOICES, rng=self.rng)
        if not offer:
            return None
        pick, _ = self._pick_from_offer(offer, prefer)
        lo, hi = int(pick["lo"]), int(pick["hi"])
        val = self._r().randint(min(lo, hi), max(lo, hi))
        m = Mod(
            pick["family"],
            side,
            int(pick["tier"]),
            int(pick["ilvl"]),
            val,
            pick["text"],
            pick["tags"],
            fractured=True,
            lo=min(lo, hi),
            hi=max(lo, hi),
        )
        it.mods.append(m)
        return m

    def _filter_bloodmarks(
        self,
        it: Item,
        pool_bms: list[dict[str, Any]],
        bm_tag: str | None,
        held_families: set[str],
    ) -> list[dict[str, Any]]:
        """Filter bloodmarks by item level, Conquerors faction tag, and mod-group exclusions."""
        elig = [b for b in pool_bms if int(b.get("ilvl", 65)) <= it.ilvl]
        if bm_tag:
            tagged = [b for b in elig if bm_tag in (b.get("tags") or ())]
            if tagged:
                elig = tagged
            elif any(
                any(str(t).startswith("conquerors_") for t in (b.get("tags") or ()))
                for b in elig
            ):
                return []
        excluded = self.pool.excluded_by(held_families)
        held_groups: frozenset[str] = frozenset().union(*(self.pool.groups_of(f) for f in held_families))
        out: list[dict[str, Any]] = []
        for b in elig:
            fam = str(b.get("family") or "")
            if fam and fam in excluded:
                continue
            if held_groups and not mod_groups({"family": fam or str(b.get("text") or ""), **b}).isdisjoint(held_groups):
                continue
            out.append(b)
        return out

    def op_reveal_forgemark(self, it: Item, st: dict[str, Any]) -> bool:
        """Open all pending unrevealed Forgemarks, Upgrading Forgemarks, and Bloodmarks
        at Varric's Reforging Bench into Fractured mods simultaneously.

        In PoE 2 1.0 / 1.0.1 you can stack multiple Forgemarks (+ up to 1 Bloodvial) onto
        distinct mods before clicking Reveal once, locking all pending veils as Fractured.
        Each Forgemark or Bloodmark veil resolves via its own 3-option distinct-family draw
        (excluding families already present on the item).
        """
        if it.corrupted:
            return False
        marks = [
            m for m in it.mods
            if m.family in ("__forgemark__", "__sanguar_upgrade__", "__bloodmark__") and m.unrevealed
        ]
        if not marks:
            return False
        prefer = st.get("prefer") or []
        revealed_any = False
        for mark in marks:
            target_side = mark.side
            if mark.family == "__sanguar_upgrade__":
                orig_fam = next(iter(mark.tags), None)
                it.remove(mark)
                if orig_fam and orig_fam in self.pool._by_family:
                    _, fam_obj = self.pool.find_family(orig_fam)
                    val = self._r().randint(mark.lo, mark.hi)
                    it.mods.append(Mod(
                        orig_fam, target_side, mark.tier, mark.ilvl, val,
                        fam_obj["text"], fam_obj.get("tags", []),
                        fractured=True, lo=mark.lo, hi=mark.hi,
                    ))
                    revealed_any = True
                continue
            if mark.family == "__bloodmark__":
                bm_tag = next((t for t in mark.tags if t.startswith("conquerors_")), None)
                pool_bms = st.get("candidates") or self.pool.raw.get("bloodmarks") or []
                it.remove(mark)
                elig_bms = self._filter_bloodmarks(it, pool_bms, bm_tag, it.families())
                if not elig_bms:
                    continue
                picked = self._pick_bloodmark(elig_bms, prefer)
                lo, hi = int(picked.get("lo", 1)), int(picked.get("hi", 1))
                val = self._r().randint(min(lo, hi), max(lo, hi))
                bm_tags = list(dict.fromkeys(["bloodmark", *(picked.get("tags") or ())]))
                it.mods.append(Mod(
                    str(picked.get("family", "bloodmark")),
                    "suffix",
                    1,
                    int(picked.get("ilvl", mark.ilvl or 65)),
                    val,
                    str(picked.get("text", "Bloodmark Modifier")),
                    bm_tags,
                    fractured=True,
                    lo=min(lo, hi),
                    hi=max(lo, hi),
                ))
                revealed_any = True
                continue
            min_ilvl = int(st["min_ilvl"]) if "min_ilvl" in st else int(mark.ilvl)
            it.remove(mark)
            rolled = self._roll_forgemark_choice(it, target_side, min_ilvl, prefer)
            if rolled is None:
                continue
            revealed_any = True
        return revealed_any

    def _pick_bloodmark(
        self, options: list[dict[str, Any]], prefer: list[Any] | None = None
    ) -> dict[str, Any]:
        """Draw up to 3 distinct mod-group Bloodmark options at the Reforging Bench and pick best matching `prefer`."""
        entries = [
            {
                **b,
                "family": str(b.get("family", "bloodmark")),
                "group": b.get("group") or b.get("family") or b.get("text") or f"__bm_{i}",
                "tier": int(b.get("tier", 1)),
                "hi": int(b.get("hi", 1)),
                "weight": float(b.get("weight") or HIDDEN_WEIGHT),
            }
            for i, b in enumerate(options)
        ]
        groups = {mod_groups(e) for e in entries}
        # With 3 Reforging Bench choices for <= 3 distinct single-entry groups, all options are shown.
        if len(entries) > min(len(groups), CHOICES) and any(
            (b.get("weight") or 0) <= 1 or b.get("weight_known") is False for b in options
        ):  # 1 is a placeholder
            self.estimates.add("hidden_weights")
        offer = draw_offer(entries, k=CHOICES, rng=self.rng)
        pick, _ = self._pick_from_offer(offer, prefer or [])
        return pick

    def op_bloodvial(self, it: Item, st: dict[str, Any]) -> bool:
        """PoE 2 1.0.1 Bloodvial (`Bloodvial of Eldra / Rithva / Sevira / Komaki`, `Bloodstone of Sevira`).

        Replaces a chosen non-fractured Suffix with a **Fractured** Bloodmark modifier from the
        slot's Bloodmark pool via a 3-option distinct-family Reforging Bench reveal (or stacks an
        unrevealed Bloodmark veil via `unrevealed_only=True` to reveal alongside Forgemarks via
        `op_reveal_forgemark`, max 1 Bloodmark per item).
        Enforces PoE 2 1.0.1 slot eligibility, bloodmark faction tags, and item-level gates:
        - `Bloodvial of Eldra` (`ilvl >= 65`): Helmet, Boots, Gloves, Body Armour, Shield, Focus, Buckler.
        - `Bloodvial of Rithva` (`ilvl >= 65`): Amulets & Rings (`conquerors_maraketh_mod`).
        - `Bloodvial of Sevira` (`ilvl >= 65`, drop level 75): Amulets & Belts (`conquerors_vampire_mod`).
        - `Bloodvial of Komaki` (`ilvl >= 65`): Weapons incl. Sceptres (`conquerors_karui_mod`).
        - `Bloodstone of Sevira` (`ilvl >= 0`): Jewels (`conquerors_vampire_jewel_mod`).
        """
        if it.corrupted or it.rarity != "rare":
            return False
        if it.has_fractured() or it.has_bloodmark():
            return False
        name = st.get("name") or st.get("bloodvial") or "Bloodvial of Eldra"
        rule = _resolve_bloodvial_rule(name)
        req_ilvl = int(rule["min_ilvl"]) if rule is not None else 65
        if it.ilvl < req_ilvl:
            return False

        # Enforce 1.0.1 slot eligibility whenever the item base or pool slot is classifiable.
        if rule is not None:
            slot = (
                classify_item_slot(it.base)
                or classify_item_slot(st.get("slot"))
                or classify_item_slot(self.pool.raw.get("slot"))
            )
            if slot is not None and slot not in rule["slots"]:
                return False

        target_fams = st.get("target_families") or ([st["target_family"]] if st.get("target_family") else None)
        keep_fams = set(st.get("keep_families") or [])
        suffixes = [
            m for m in it.mods
            if m.side == "suffix"
            and not m.fractured
            and not m.unrevealed
            and (target_fams is None or m.family in target_fams)
            and m.family not in keep_fams
        ]
        if not suffixes:
            return False
        chosen = suffixes[0] if target_fams else self._r().choice(suffixes)

        pool_bms = st.get("candidates") or self.pool.raw.get("bloodmarks") or []
        bm_tag = rule.get("bloodmark_tag") if rule is not None else None
        kept_families = {m.family for m in it.mods if m is not chosen and not m.unrevealed}
        elig_bms = self._filter_bloodmarks(it, pool_bms, bm_tag, kept_families)
        if not elig_bms:
            return False

        self.pay(it, name)
        it.remove(chosen)
        if st.get("unrevealed_only", False):
            v_tags = [bm_tag] if bm_tag else []
            it.mods.append(Mod(
                "__bloodmark__",
                "suffix",
                0,
                req_ilvl,
                0,
                f"Unrevealed Bloodmark ({name})",
                v_tags,
                unrevealed=True,
            ))
            return True
        picked = self._pick_bloodmark(elig_bms, st.get("prefer"))
        lo, hi = int(picked.get("lo", 1)), int(picked.get("hi", 1))
        val = self._r().randint(min(lo, hi), max(lo, hi))
        bm_tags = list(dict.fromkeys(["bloodmark", *(picked.get("tags") or ())]))
        it.mods.append(Mod(
            str(picked.get("family", "bloodmark")),
            "suffix",
            1,
            int(picked.get("ilvl", req_ilvl)),
            val,
            str(picked.get("text", "Bloodmark Modifier")),
            bm_tags,
            fractured=True,
            lo=min(lo, hi),
            hi=max(lo, hi),
        ))
        return True

    def op_stop_if(self, it: Item, st: dict[str, Any]) -> Any:
        if evaluate_expr(st["when"], it.features()):
            it.exit_reason = st.get("label", "stopped")
            return "STOP"
        return True

    op_abort_if = op_stop_if

    def op_branch(self, it: Item, st: dict[str, Any]) -> Any:
        steps = st["then"] if evaluate_expr(st["when"], it.features()) else st.get("else", [])
        return self.run_steps(it, steps)

    def op_loop(self, it: Item, st: dict[str, Any]) -> Any:
        max_iters = int(st.get("max_iters", 20))
        until = st.get("until")
        steps = st.get("steps", [])
        for _ in range(max_iters):
            if until and evaluate_expr(until, it.features()):
                break
            r = self.run_steps(it, steps)
            if r == "STOP":
                return "STOP"
        return True

    def run_steps(self, it: Item, steps: list[dict[str, Any]]) -> Any:
        for st in steps:
            if "when" in st and st["op"] not in ("stop_if", "abort_if", "branch"):
                if not evaluate_expr(st["when"], it.features()):
                    continue
            fn = getattr(self, "op_" + st["op"], None)
            if not fn:
                raise SystemExit(f"unknown op {st['op']!r}")
            if it.corrupted and st["op"] not in ("gate", "stop_if", "abort_if", "branch", "loop"):
                continue
            until = st.get("until")
            reps = int(st.get("times", 1)) if not until else int(st.get("max_reps", 50))
            for _ in range(reps):
                if until and evaluate_expr(until, it.features()):
                    break
                r = fn(it, st)
                it.log.append((st["op"], r))
                if r == "STOP":
                    return "STOP"
                if r is False:
                    break
        return True

    def craft(self) -> Item:
        it = self.start()
        r = self.run_steps(it, self.recipe.get("steps", []))
        if r != "STOP":
            it.stage_reached = "finished"
            it.exit_reason = "finished"
        return it
