"""Ranks the possible next crafting actions on an item by exact odds and cost."""
from __future__ import annotations

from typing import Any

from .model import (
    CATALYST_TAG_MAP,
    CURRENCY_MIN_ILVL,
    DEFAULT_LICH_WEIGHT,
    GNAWED_BONE_MAX_ILVL,
    Item,
)
from .odds import (
    _ABYSSAL_LORD_OMENS,
    _catalyst_fill_cost,
    _lookup_price,
    _slot_craft_rules,
    confidence_tries,
    exact_add_distribution,
    exact_desecrate_hit_prob,
    exact_double_exalt_hit_prob,
)


def compare_next_actions(
    item: Item,
    target_families: list[str],
    max_tier: int,
    prices: dict[str, float],
    side: str | None = None,
    lich_weight: float = DEFAULT_LICH_WEIGHT,
    blocked_families: set[str] | list[str] | None = None,
    side_split: bool = False,
    include_greater_exalt_omen: bool = True,
    allow_catalysts: bool | None = None,
) -> list[dict[str, Any]]:
    """Exact comparison of every candidate next orb/omen/catalyst on `item`.

    Includes closed-form 63% / 80% / 90% confidence-interval tries & costs, optional
    mod-blocking gain comparison (`blocked_families`), optional 50/50 `side_split`,
    and exact 2-mod without-replacement `Omen of Greater Exaltation` math.
    """
    tset = set(target_families)
    bset = {f.strip() for f in (blocked_families or ()) if f and f.strip()} or None

    def _is_hit(d: dict[str, Any]) -> bool:
        if d["family"] not in tset:
            return False
        return max_tier <= 0 or d["tier"] <= 0 or d["tier"] <= max_tier

    def _make_row(
        action: str,
        prob: float,
        cost_ex: float,
        top_hits: list[dict[str, Any]],
        unblocked_prob: float | None = None,
    ) -> dict[str, Any]:
        ci = confidence_tries(prob, cost_ex)
        row: dict[str, Any] = {
            "action": action,
            "prob": prob,
            "cost_ex": cost_ex,
            "ev_cost_to_hit_ex": cost_ex / prob,
            "top_hits": top_hits,
            **ci,
        }
        if bset is not None and unblocked_prob is not None:
            row["unblocked_prob"] = unblocked_prob
            row["gain_pct"] = (
                ((prob - unblocked_prob) / unblocked_prob * 100.0) if unblocked_prob > 0 else 0.0
            )
        return row

    results: list[dict[str, Any]] = []
    if getattr(item, "corrupted", False):
        return results
    slot_allow_cat, preserved_bone, ancient_bone, allow_lord_omens = _slot_craft_rules(item.base)
    can_catalyse = slot_allow_cat if allow_catalysts is None else bool(allow_catalysts)
    greater_ex_omen_cost = float(prices.get("Omen of Greater Exaltation", 10.0))

    # 1. Exalt variants (normal, greater, perfect) x optional side omen x optional Greater Exaltation omen
    if item.rarity == "rare" and (item.open_side("prefix") or item.open_side("suffix")):
        side_opts = [side] if side else [None]
        if side is None:
            if item.open_side("prefix") and item.open_side("suffix"):
                side_opts = [None, "prefix", "suffix"]

        target_tags = set()
        for fam in tset:
            target_tags.update(item.pool.family_tags(fam))
        cat_omen_cost = float(prices.get("Omen of Catalysing Exaltation", 16.0))

        for grade, orb_name in (
            ("normal", "Exalted Orb"),
            ("greater", "Greater Exalted Orb"),
            ("perfect", "Perfect Exalted Orb"),
        ):
            orb_cost = float(prices.get(orb_name, 1.0))
            for s in side_opts:
                if s and not item.open_side(s):
                    continue
                omen_cost = 0.0
                label_side = ""
                if s and item.open_side("prefix") and item.open_side("suffix"):
                    omen_name = "Omen of Sinistral Exaltation" if s == "prefix" else "Omen of Dextral Exaltation"
                    omen_cost = float(prices.get(omen_name, 5.0))
                    label_side = f" + {'Sinistral' if s == 'prefix' else 'Dextral'}"

                dist = exact_add_distribution(
                    item, side=s, grade=grade, blocked_families=bset, side_split=side_split
                )
                p = sum(d["prob"] for d in dist if _is_hit(d))
                p_unblk = None
                if bset is not None:
                    dist_u = exact_add_distribution(item, side=s, grade=grade, side_split=side_split)
                    p_unblk = sum(d["prob"] for d in dist_u if _is_hit(d))
                cost = orb_cost + omen_cost
                if p > 0:
                    results.append(_make_row(
                        f"{orb_name}{label_side}",
                        p,
                        cost,
                        sorted([d for d in dist if _is_hit(d)], key=lambda x: -x["prob"])[:4],
                        unblocked_prob=p_unblk,
                    ))

                # Omen of Greater Exaltation (2 mods without replacement) when >= 2 slots open
                avail_slots = (
                    item.open_slots(s) if s is not None
                    else item.open_slots("prefix") + item.open_slots("suffix")
                )
                if include_greater_exalt_omen and avail_slots >= 2:
                    p2 = exact_double_exalt_hit_prob(
                        item, _is_hit, side=s, grade=grade,
                        blocked_families=bset, side_split=side_split,
                    )
                    if p2 > p + 1e-9:
                        p2_unblk = None
                        if bset is not None:
                            p2_unblk = exact_double_exalt_hit_prob(
                                item, _is_hit, side=s, grade=grade, side_split=side_split
                            )
                        results.append(_make_row(
                            f"{orb_name}{label_side} + Greater Exalt Omen",
                            p2,
                            cost + greater_ex_omen_cost,
                            [],
                            unblocked_prob=p2_unblk,
                        ))

                # Catalysing Exaltation for every catalyst whose tag appears on a target family (Rings/Amulets only)
                if not can_catalyse:
                    continue
                for cat_name, tag in CATALYST_TAG_MAP.items():
                    if tag not in target_tags:
                        continue
                    cat_fill = _catalyst_fill_cost(item, cat_name, prices)
                    dist_c = exact_add_distribution(
                        item, side=s, grade=grade, bias_tag=tag, quality=float(item.max_quality),
                        blocked_families=bset, side_split=side_split,
                    )
                    pc = sum(d["prob"] for d in dist_c if _is_hit(d))
                    cc = orb_cost + omen_cost + cat_omen_cost + cat_fill
                    if pc > p + 1e-6:
                        pc_unblk = None
                        if bset is not None:
                            dist_cu = exact_add_distribution(
                                item, side=s, grade=grade, bias_tag=tag,
                                quality=float(item.max_quality), side_split=side_split,
                            )
                            pc_unblk = sum(d["prob"] for d in dist_cu if _is_hit(d))
                        results.append(_make_row(
                            f"{cat_name} ({item.max_quality}%) + Catalysing + {orb_name}{label_side}",
                            pc,
                            cc,
                            sorted([d for d in dist_c if _is_hit(d)], key=lambda x: -x["prob"])[:4],
                            unblocked_prob=pc_unblk,
                        ))
                        if include_greater_exalt_omen and avail_slots >= 2:
                            pc2 = exact_double_exalt_hit_prob(
                                item, _is_hit, side=s, grade=grade,
                                bias_tag=tag, quality=float(item.max_quality),
                                blocked_families=bset, side_split=side_split,
                            )
                            if pc2 > pc + 1e-9:
                                pc2_unblk = None
                                if bset is not None:
                                    pc2_unblk = exact_double_exalt_hit_prob(
                                        item, _is_hit, side=s, grade=grade,
                                        bias_tag=tag, quality=float(item.max_quality),
                                        side_split=side_split,
                                    )
                                results.append(_make_row(
                                    f"{cat_name} ({item.max_quality}%) + Catalysing + {orb_name}{label_side} + Greater Exalt Omen",
                                    pc2,
                                    cc + greater_ex_omen_cost,
                                    [],
                                    unblocked_prob=pc2_unblk,
                                ))

    # 2. Desecration (Preserved / Ancient Collarbone, 0 or 1 Echoes)
    if item.rarity == "rare" and not item.has_desecrated():
        d_sides = [side] if side else [s for s in ("prefix", "suffix") if item.open_side(s)]
        for s in d_sides:
            if not item.open_side(s):
                continue
            omen_cost = 0.0
            label_side = ""
            if item.open_side("prefix") and item.open_side("suffix"):
                oname = "Omen of Sinistral Necromancy" if s == "prefix" else "Omen of Dextral Necromancy"
                omen_cost = float(prices.get(oname, 1.5))
                label_side = f" + {'Sinistral' if s == 'prefix' else 'Dextral'} Necro"

            bone_opts: list[tuple[str, int]] = [(preserved_bone, 0)]
            gnawed_bone = preserved_bone.replace("Preserved ", "Gnawed ")
            if item.ilvl <= GNAWED_BONE_MAX_ILVL and gnawed_bone in prices:
                bone_opts.insert(0, (gnawed_bone, 0))
            if item.ilvl >= CURRENCY_MIN_ILVL["ancient_bone"]:
                bone_opts.append((ancient_bone, CURRENCY_MIN_ILVL["ancient_bone"]))
            for bone, min_ilvl in bone_opts:
                entries = item.desecrated_candidates(
                    side=s, poolname=None, include_normal=True,
                    lich_weight=lich_weight, min_ilvl=min_ilvl,
                    blocked_families=bset,
                )
                entries_u = (
                    item.desecrated_candidates(
                        side=s, poolname=None, include_normal=True,
                        lich_weight=lich_weight, min_ilvl=min_ilvl,
                    )
                    if bset is not None
                    else None
                )
                for echoes in (0, 1):
                    p = exact_desecrate_hit_prob(entries, _is_hit, k=3, echoes=echoes)
                    if p <= 1e-12:
                        continue
                    p_unblk = (
                        exact_desecrate_hit_prob(entries_u, _is_hit, k=3, echoes=echoes)
                        if entries_u is not None
                        else None
                    )
                    # PoE 2 1.0 / 1.0.1: Omen of Abyssal Echoes must be activated before
                    # opening the Well of Souls and is ALWAYS consumed upfront on reveal.
                    echo_cost = float(echoes) * float(prices.get("Omen of Abyssal Echoes", 110.0)) if echoes > 0 else 0.0
                    cost = float(prices.get(bone, 195.0)) + omen_cost + echo_cost
                    results.append(_make_row(
                        f"{bone} ({s}){label_side}" + (" + Echoes" if echoes else ""),
                        p,
                        cost,
                        [],
                        unblocked_prob=p_unblk,
                    ))

            # Faction omens if any target is a Lich mod (Jewellery & Weapons only in PoE2 1.0)
            if not allow_lord_omens:
                continue
            bone_short = preserved_bone.split()[-1]
            for poolname, omen_names in _ABYSSAL_LORD_OMENS:
                entries = item.desecrated_candidates(
                    side=s, poolname=poolname, include_normal=False, blocked_families=bset
                )
                p0 = exact_desecrate_hit_prob(entries, _is_hit, k=3, echoes=0)
                if p0 <= 0:
                    continue
                entries_u = (
                    item.desecrated_candidates(side=s, poolname=poolname, include_normal=False)
                    if bset is not None
                    else None
                )
                lord_omen_cost = _lookup_price(prices, omen_names, 1.5)
                for echoes in (0, 1):
                    p = exact_desecrate_hit_prob(entries, _is_hit, k=3, echoes=echoes)
                    p_unblk = (
                        exact_desecrate_hit_prob(entries_u, _is_hit, k=3, echoes=echoes)
                        if entries_u is not None
                        else None
                    )
                    echo_cost = float(echoes) * float(prices.get("Omen of Abyssal Echoes", 110.0)) if echoes else 0.0
                    cost = float(prices.get(preserved_bone, 195.0)) + omen_cost + lord_omen_cost + echo_cost
                    results.append(_make_row(
                        f"{bone_short} + {poolname.title()} Omen ({s}){label_side}" + (" + Echoes" if echoes else ""),
                        p,
                        cost,
                        [],
                        unblocked_prob=p_unblk,
                    ))

    results.sort(key=lambda r: r["ev_cost_to_hit_ex"])
    return results
