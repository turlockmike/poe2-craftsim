"""PoE 2 (1.0) crafting action engine for single crafts and batch profit funnels."""
from __future__ import annotations

import random
import warnings
from typing import Any

from .model import (
    CATALYST_TAG_MAP,
    CURRENCY_MIN_ILVL,
    DEFAULT_LICH_WEIGHT,
    GNAWED_BONE_MAX_ILVL,
    OMEN_POOL,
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
)


def _draw_desecrate_offer(
    entries: list[dict[str, Any]],
    k: int = 3,
    rng: random.Random | None = None,
) -> list[dict[str, Any]]:
    """Weighted draw of `k` modifiers from distinct mod groups, without replacement."""
    r = rng if rng is not None else random
    pool = list(entries)
    offer: list[dict[str, Any]] = []
    while len(offer) < k and pool:
        weights = [e["weight"] for e in pool]
        chosen = r.choices(pool, weights)[0]
        offer.append(chosen)
        group = chosen.get("group") or chosen["family"]
        pool = [e for e in pool if (e.get("group") or e["family"]) != group]
    return offer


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
        self.lich_weight = float(recipe.get("lich_weight", DEFAULT_LICH_WEIGHT))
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

    def price(self, name: str, default: float | None = None) -> float:
        if name in self.prices:
            return float(self.prices[name])
        if default is not None:
            return float(default)
        raise SystemExit(f"no price for {name!r}; add it to sim/prices.json or recipe 'prices'")

    def pay(self, item: Item, name: str, qty: float = 1, default: float | None = None) -> float:
        c = self.price(name, default) * qty
        item.cost += c
        return c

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
        self.pay(it, name, default=1)
        it.rarity = "magic"
        it.roll(
            min_ilvl=mi,
            family_exemption=self.family_exemption,
            rng=self.rng,
            side_split=bool(st.get("side_split", self.side_split)),
        )
        return True

    def op_alchemy(self, it: Item, st: dict[str, Any]) -> bool:
        """Patch 0.5 Orb of Alchemy: upgrades Normal or wipes Magic -> 4-mod Rare.

        Supports optional `side` ("prefix" = Omen of Sinistral Alchemy max prefixes,
        "suffix" = Omen of Dextral Alchemy max suffixes).
        """
        if it.rarity not in ("normal", "magic"):
            return False
        side = st.get("side")
        self.pay(it, "Orb of Alchemy", default=1.0)
        if side == "prefix":
            self.pay(it, "Omen of Sinistral Alchemy", default=5.0)
        elif side == "suffix":
            self.pay(it, "Omen of Dextral Alchemy", default=5.0)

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
                if it.roll(side=side, family_exemption=self.family_exemption, rng=self.rng) is None:
                    break

        while it.nmods() < target_total:
            m = it.roll(
                family_exemption=self.family_exemption,
                rng=self.rng,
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
        self.pay(it, name, default=1)
        it.roll(
            min_ilvl=mi,
            family_exemption=self.family_exemption,
            rng=self.rng,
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
        self.pay(it, name, default=1.2)
        if side:
            omen = "Omen of Sinistral Coronation" if side == "prefix" else "Omen of Dextral Coronation"
            self.pay(it, omen, default=5)
        it.rarity = "rare"
        it.roll(
            side=side,
            min_ilvl=mi,
            homogenise=homog,
            family_exemption=self.family_exemption,
            rng=self.rng,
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

        self.pay(it, name, default=1)
        if side:
            # In PoE 2: Sinistral = Prefix, Dextral = Suffix
            # (Keep backward-compatible pricing lookup for both omens)
            omen = "Omen of Sinistral Exaltation" if side == "prefix" else "Omen of Dextral Exaltation"
            self.pay(it, omen, default=5)
        if double:
            self.pay(it, "Omen of Greater Exaltation", default=10)

        bias_tag = None
        bias = 1.0
        if catalyse:
            self.pay(it, "Omen of Catalysing Exaltation", default=16)
            bias_tag = it.quality_tag
            if "bias" in st:
                bias = max(1.0, float(st["bias"]) * (it.quality / 20.0))
            elif "cat_exalt_bias" in self.recipe:
                bias = max(1.0, float(self.recipe["cat_exalt_bias"]) * (it.quality / 20.0))
            else:
                bias = catalyst_factor(it.quality)

        homog = bool(st.get("homogenise", False))
        if homog:
            self._warn_legacy_homogenise("op_exalt")
        side_split = bool(st.get("side_split", self.side_split))
        added_any = False
        for _ in range(count):
            m = it.roll(
                side=side,
                min_ilvl=mi,
                bias_tag=bias_tag,
                bias=bias,
                homogenise=homog,
                family_exemption=self.family_exemption,
                rng=self.rng,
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
        side = st.get("side")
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
        self.pay(it, name, default=25)
        if side:
            omen = "Omen of Sinistral Erasure" if side == "prefix" else "Omen of Dextral Erasure"
            self.pay(it, omen, default=1000)
        if whittle:
            self.pay(it, "Omen of Whittling", default=1000)
            low = min(1 if m.unrevealed else m.ilvl for m in pool)
            pool = [m for m in pool if (1 if m.unrevealed else m.ilvl) == low]

        gone = self._r().choice(pool)
        it.remove(gone)
        it.roll(
            min_ilvl=mi,
            family_exemption=self.family_exemption,
            rng=self.rng,
        )
        return True

    def op_annul(self, it: Item, st: dict[str, Any]) -> bool:
        """Orb of Annulment with optional `side` (Sinistral/Dextral Annulment),
        `desecrated_only=True` (Omen of Light), and `count=2` (Greater Annulment)."""
        if it.corrupted:
            return False
        side = st.get("side")
        desecrated_only = bool(st.get("desecrated_only", False) or st.get("omen") == "Omen of Light")
        count = int(st.get("count", 1))

        pool = [m for m in it.mods if not m.fractured]
        if side:
            pool = [m for m in pool if m.side == side]
        if desecrated_only:
            pool = [m for m in pool if m.desecrated]
        if not pool:
            return False

        self.pay(it, "Orb of Annulment", default=165)
        if side:
            omen = "Omen of Sinistral Annulment" if side == "prefix" else "Omen of Dextral Annulment"
            self.pay(it, omen, default=1000)
        if desecrated_only:
            self.pay(it, "Omen of Light", default=1000)
        if count >= 2:
            self.pay(it, "Omen of Greater Annulment", default=200)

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
            self.pay(it, "Orb of Annulment", default=165)
            self.pay(it, "Omen of Whittling", default=1000)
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
                return e.get("text", fam["text"]), list(e.get("tags", fam.get("tags", [])))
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
            self.pay(it, name)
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
        remove_side = st.get("remove_side") or st.get("side")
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

        self.pay(it, name)
        if st.get("remove_side") or st.get("side"):
            rs = st.get("remove_side") or st.get("side")
            omen = "Omen of Sinistral Crystallisation" if rs == "prefix" else "Omen of Dextral Crystallisation"
            self.pay(it, omen, default=200)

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
        - `pool` / `pool_omen`: "ulaman" | "amanamu" | "kurgal" -> faction-exclusive pool
        - `include_normal`: defaults to True when no faction omen is used, False with faction omen
        - `prefer`: list of family names OR `{"family": ..., "max_tier": ...}` dicts in priority order
        - `echoes`: max Omen of Abyssal Echoes rerolls per bone (default 0)
        - `light_retries`: max `Omen of Light + Annul` retries if reveal fails `accept` / `prefer` (default 0)
        - `accept`: optional feature expression (e.g. `"t2flats >= 3"`) determining when a reveal is good enough
          to stop `light_retries` (defaults to matching any item in `prefer`)
        - `unrevealed_only`: if True, leaves a veiled/unrevealed Desecrated modifier slot
        """
        if it.corrupted or it.rarity != "rare":
            return False
        if it.has_desecrated():
            return False

        bone = st.get("bone", "Preserved Collarbone")
        if "Gnawed" in bone and it.ilvl > GNAWED_BONE_MAX_ILVL:
            return False
        min_ilvl = self.ancient_min if "Ancient" in bone else int(st.get("min_ilvl", 0))
        if min_ilvl > 0 and it.ilvl < min_ilvl:
            return False

        omen = st.get("omen") or ""
        side = st.get("side")
        if side is None:
            if "Sinistral Necromancy" in omen:
                side = "prefix"
            elif "Dextral Necromancy" in omen:
                side = "suffix"
            else:
                open_sides = [s for s in ("prefix", "suffix") if it.open_side(s)]
                side = self._r().choice(open_sides) if open_sides else self._r().choice(["prefix", "suffix"])

        # Handle full target side: Sinistral/Dextral Necromancy on a 3/3 target side (even when opposite
        # side < 3) or explicit allow_full=True removes 1 random unfractured, revealed mod on that side.
        is_side_necro = (
            ("Sinistral Necromancy" in omen and side == "prefix")
            or ("Dextral Necromancy" in omen and side == "suffix")
        )
        allow_full = st.get("allow_full")
        if allow_full is None:
            allow_full = is_side_necro
        removed_for_full: Mod | None = None
        if not it.open_side(side):
            if not allow_full:
                return False
            rem_pool = [m for m in it.mods if not m.fractured and not m.unrevealed and m.side == side]
            if not rem_pool:
                return False
            removed_for_full = self._r().choice(rem_pool)
            it.remove(removed_for_full)

        poolname = st.get("pool") or OMEN_POOL.get(st.get("pool_omen", ""), None)
        # Verified in AbyssBenchTicketTypes.datc64: Gnawed bones have allows_lord_omens=False.
        if "Gnawed" in bone and (poolname or st.get("pool_omen")):
            if removed_for_full is not None:
                it.mods.append(removed_for_full)
            return False
        include_normal = st.get("include_normal", None)
        lich_weight = float(st.get("lich_weight", self.lich_weight))

        if st.get("unrevealed_only", False):
            self.pay(it, bone)
            if omen:
                self.pay(it, omen, default=1.5)
            it.mods.append(Mod(
                "__unrevealed__", side, 0, 1, 0, "Unrevealed Desecrated Modifier",
                desecrated=True, unrevealed=True,
            ))
            return True

        prefer = st.get("prefer", [])
        accept_expr = st.get("accept")
        max_echoes = int(st.get("echoes", 0))
        max_light = int(st.get("light_retries", 0))

        def _matches_pref(entry: dict[str, Any], pref: Any) -> bool:
            if isinstance(pref, str):
                return entry["family"] == pref
            if isinstance(pref, dict):
                if entry["family"] != pref.get("family"):
                    return False
                mt = pref.get("max_tier")
                if mt is not None and entry["tier"] > 0 and entry["tier"] > mt:
                    return False
                return True
            return False

        def _pick_from_offer(offer: list[dict[str, Any]]) -> tuple[dict[str, Any], bool]:
            for pref in prefer:
                matches = [o for o in offer if _matches_pref(o, pref)]
                if matches:
                    # Pick best tier (lowest tier number > 0, else first)
                    best = min(matches, key=lambda o: (o["tier"] if o["tier"] > 0 else 99, -o["hi"]))
                    return best, True
            return self._r().choice(offer), False

        attempt = 0
        while True:
            options = it.desecrated_candidates(
                side=side,
                poolname=poolname,
                include_normal=include_normal,
                lich_weight=lich_weight,
                min_ilvl=min_ilvl,
                family_exemption=self.family_exemption,
            )
            if not options:
                if attempt == 0 and removed_for_full is not None:
                    it.mods.append(removed_for_full)
                return False

            self.pay(it, bone)
            if omen:
                self.pay(it, omen, default=1.5)
            if st.get("pool_omen"):
                self.pay(it, st["pool_omen"], default=1.5)

            if max_echoes > 0:
                # PoE 2 1.0 / 1.0.1: Omen of Abyssal Echoes must be activated BEFORE
                # opening the Well of Souls and is ALWAYS consumed on reveal, even if
                # you pick from the first 3-mod offer without clicking reroll.
                self.pay(it, "Omen of Abyssal Echoes", default=110)

            rerolls = max_echoes
            rerolls_used = 0
            while True:
                offer = _draw_desecrate_offer(options, k=3, rng=self.rng)
                pick, hit_pref = _pick_from_offer(offer)
                if hit_pref or rerolls <= 0:
                    break
                rerolls -= 1
                rerolls_used += 1
                if rerolls_used > 1:
                    self.pay(it, "Omen of Abyssal Echoes", default=110)

            val = self._r().randint(pick["lo"], pick["hi"])
            mod = Mod(
                pick["family"], side, pick["tier"],
                int(st.get("mod_ilvl", pick["ilvl"])),
                val, pick["text"], pick["tags"],
                desecrated=True, lo=pick["lo"], hi=pick["hi"],
            )
            it.mods.append(mod)

            accepted = evaluate_expr(accept_expr, it.features()) if accept_expr else hit_pref
            if accepted or attempt >= max_light:
                return True

            # Retry via Omen of Light + Orb of Annulment (removes ONLY the desecrated mod)
            attempt += 1
            self.pay(it, "Omen of Light", default=1000)
            self.pay(it, "Orb of Annulment", default=165)
            it.remove(mod)

    def op_catalyst(self, it: Item, st: dict[str, Any]) -> bool:
        """Apply Catalysts using exact Craft-of-Exile ilvl quality gain (or explicit `per_use`)."""
        name = st["name"]
        tag = st.get("tag") or CATALYST_TAG_MAP.get(name)
        if not tag:
            raise SystemExit(f"catalyst step needs 'tag' for {name!r}")
        if it.quality_tag and it.quality_tag != tag:
            it.quality = 0
        it.quality_tag = tag

        target_q = float(st.get("target", it.max_quality))
        target_q = min(target_q, float(it.max_quality))
        until_cap = bool(st.get("until_cap", "uses" not in st))
        max_uses = int(st.get("uses", 50 if until_cap else 1))
        per_override = st.get("per_use", self.recipe.get("catalyst_per_use"))

        applied = False
        for _ in range(max_uses):
            if it.quality >= target_q - 1e-9:
                break
            self.pay(it, name)
            gain = float(per_override) if per_override is not None else float(catalyst_gain(it.ilvl, self.rng))
            it.quality = min(float(it.max_quality), it.quality + gain)
            applied = True
        return applied

    def op_fracture(self, it: Item, st: dict[str, Any]) -> bool:
        """PoE 2 1.0 Fracturing Orb: requires uncorrupted, non-fractured Rare with
        >= 4 fracturable (non-desecrated, non-unrevealed) explicit mods.
        Desecrated modifiers cannot be fractured and do not count toward the 4-mod gate.
        """
        if it.corrupted or it.rarity != "rare" or it.has_fractured():
            return False
        cands = [m for m in it.mods if not m.fractured and not m.desecrated and not m.unrevealed]
        if len(cands) < 4:
            return False
        self.pay(it, "Fracturing Orb", default=2000)
        chosen = self._r().choice(cands)
        chosen.fractured = True
        return True

    def op_divine(self, it: Item, st: dict[str, Any]) -> bool:
        if not it.mods:
            return False
        self.pay(it, "Divine Orb", default=270)
        r = self._r()
        for m in it.mods:
            if not m.unrevealed and m.hi > m.lo:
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

        default_ex = {"Blazing Flux": 10.5, "Crackling Flux": 11.1, "Chilling Flux": 13.8, "Void Flux": 17.3}[name]
        self.pay(it, name, default=default_ex)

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
        if any(m.fractured for m in it.mods):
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
            self.pay(it, name, default=5.0)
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

        default_ex = 55.0 if min_ilvl == 35 else (450.0 if min_ilvl >= 50 else 2.0)
        self.pay(it, name, default=default_ex)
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

        rolled = it.roll(
            side=target_side,
            min_ilvl=min_ilvl,
            family_exemption=self.family_exemption,
            rng=self.rng,
        )
        if rolled is None:
            return False
        rolled.fractured = True
        return True

    def op_reveal_forgemark(self, it: Item, st: dict[str, Any]) -> bool:
        """Open all pending unrevealed Forgemarks, Upgrading Forgemarks, and Bloodmarks
        at Varric's Reforging Bench into Fractured mods simultaneously.

        In PoE 2 1.0 / 1.0.1 you can stack multiple Forgemarks (+ up to 1 Bloodvial) onto
        distinct mods before clicking Reveal once, locking all pending veils as Fractured.
        """
        if it.corrupted:
            return False
        marks = [
            m for m in it.mods
            if m.family in ("__forgemark__", "__sanguar_upgrade__", "__bloodmark__") and m.unrevealed
        ]
        if not marks:
            return False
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
                elig_bms = [b for b in pool_bms if int(b.get("ilvl", 65)) <= it.ilvl]
                if bm_tag:
                    tagged = [b for b in elig_bms if bm_tag in (b.get("tags") or ())]
                    if tagged:
                        elig_bms = tagged
                it.remove(mark)
                if not elig_bms:
                    continue
                weights = [max(1, int(b.get("weight", 1) or 1)) for b in elig_bms]
                picked = self._r().choices(elig_bms, weights=weights, k=1)[0]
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
            min_ilvl = int(st.get("min_ilvl", mark.ilvl or 35))
            it.remove(mark)
            rolled = it.roll(
                side=target_side,
                min_ilvl=min_ilvl,
                family_exemption=self.family_exemption,
                rng=self.rng,
            )
            if rolled is None:
                continue
            rolled.fractured = True
            revealed_any = True
        return revealed_any

    def op_bloodvial(self, it: Item, st: dict[str, Any]) -> bool:
        """PoE 2 1.0.1 Bloodvial (`Bloodvial of Eldra / Rithva / Sevira / Komaki`, `Bloodstone of Sevira`).

        Replaces a chosen non-fractured Suffix with a **Fractured** Bloodmark modifier from the
        slot's Bloodmark pool (or stacks an unrevealed Bloodmark veil via `unrevealed_only=True`
        to reveal alongside Forgemarks via `op_reveal_forgemark`, max 1 Bloodmark per item).
        Enforces PoE 2 1.0.1 slot eligibility, bloodmark faction tags, and item-level gates:
        - `Bloodvial of Eldra` (`ilvl >= 65`): Helmet, Boots, Gloves, Body Armour, Shield, Focus, Buckler.
        - `Bloodvial of Rithva` (`ilvl >= 65`): Amulets & Rings (`conquerors_maraketh_mod`).
        - `Bloodvial of Sevira` (`ilvl >= 75`): Amulets & Belts (`conquerors_vampire_mod`).
        - `Bloodvial of Komaki` (`ilvl >= 65`): Weapons incl. Sceptres (`conquerors_karui_mod`).
        - `Bloodstone of Sevira` (`ilvl >= 0`): Jewels (`conquerors_vampire_jewel_mod`).
        """
        if it.corrupted or it.rarity != "rare":
            return False
        if any(m.fractured for m in it.mods):
            return False
        if any(m.family == "__bloodmark__" for m in it.mods):
            return False
        name = st.get("name") or st.get("bloodvial") or "Bloodvial of Eldra"
        rule = _resolve_bloodvial_rule(name)
        req_ilvl = int(rule["min_ilvl"]) if rule is not None else (75 if "Sevira" in name else 65)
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

        pool_bms = st.get("candidates") or self.pool.raw.get("bloodmarks") or []
        elig_bms = [b for b in pool_bms if int(b.get("ilvl", 65)) <= it.ilvl]
        bm_tag = rule.get("bloodmark_tag") if rule is not None else None
        if bm_tag:
            tagged = [b for b in elig_bms if bm_tag in (b.get("tags") or ())]
            if tagged:
                elig_bms = tagged
            elif any(
                any(str(t).startswith("conquerors_") for t in (b.get("tags") or ()))
                for b in elig_bms
            ):
                # Pool has conquerors_* faction-tagged bloodmarks, none matching this Bloodvial
                return False
        if not elig_bms:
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

        self.pay(it, name, default=45.0)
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
        weights = [max(1, int(b.get("weight", 1) or 1)) for b in elig_bms]
        picked = self._r().choices(elig_bms, weights=weights, k=1)[0]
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
