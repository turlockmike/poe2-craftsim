"""Exact probability math & Single-Craft MDP optimal-policy solver.

Combines the best analytical ideas from POE2_HTC, poe2brain, and solven-eu:
1. Exact zero-noise single-step hit probabilities for Exalt (normal/greater/perfect,
   Sinistral/Dextral, Catalysing Exaltation with exact 5.0x/7.4x curves), Chaos,
   and Well-of-Souls 3-choice Desecration (exact weighted-without-replacement
   order-sum probability + exact Abyssal Echoes reroll math).
2. Exact Bellman Value Iteration MDP solver for single-item target crafts:
   finds the cheapest recovery/crafting policy at every intermediate state
   (including Catalysed Exalts, Greater/Perfect Exalts, Sinistral/Dextral omens,
   Greater Essences, Desecrate + Echoes, Annul, Omen of Light, and Restart/Buy Base),
   then validates with a Monte Carlo rollout to report p10/p50/p90/p95 cost percentiles.
"""
from __future__ import annotations

import math
import random
import warnings
from dataclasses import dataclass
from typing import Any

from .model import (
    CATALYST_TAG_MAP,
    CURRENCY_MIN_ILVL,
    DEFAULT_LICH_WEIGHT,
    GNAWED_BONE_MAX_ILVL,
    Item,
    Mod,
    Pool,
    catalyst_expected_gain,
    catalyst_factor,
)


@dataclass(frozen=True)
class TargetMod:
    """One desired modifier slot in a single-craft target."""
    label: str
    side: str                   # "prefix" | "suffix"
    families: tuple[str, ...]   # any of these families counts as a hit (e.g. ("fire_res","cold_res","ltng_res"))
    max_tier: int = 2           # tier <= max_tier (0 = any tier / essence / lich)
    allow_desecrated: bool = True
    allow_essence: bool = True

    def matches(self, fam: str, tier: int) -> bool:
        if fam not in self.families:
            return False
        if self.max_tier <= 0 or tier <= 0:
            return True
        return tier <= self.max_tier


def confidence_tries(
    prob: float,
    step_cost: float | None = None,
    levels: tuple[float, ...] = (0.63, 0.80, 0.90),
) -> dict[str, Any]:
    """Closed-form geometric confidence-interval tries & costs for single-step hit rate `prob`.

    For confidence level `c` in `(0, 1)`, the minimum attempts `n` satisfying
    `1 - (1 - p)^n >= c` is `ceil(ln(1 - c) / ln(1 - p))`.
    """
    p = float(prob)
    if p <= 0.0:
        out: dict[str, Any] = {"tries_mean": None}
        for c in levels:
            pct = int(round(c * 100))
            out[f"tries_{pct}"] = None
            out[f"cost_{pct}_ex"] = None
        return out

    if p >= 1.0:
        out = {"tries_mean": 1.0}
        for c in levels:
            pct = int(round(c * 100))
            out[f"tries_{pct}"] = 1
            out[f"cost_{pct}_ex"] = float(step_cost) if step_cost is not None else None
        return out

    log_miss = math.log1p(-p)
    out = {"tries_mean": 1.0 / p}
    for c in levels:
        pct = int(round(c * 100))
        n = max(1, int(math.ceil(math.log(1.0 - c) / log_miss - 1e-12)))
        out[f"tries_{pct}"] = n
        out[f"cost_{pct}_ex"] = (n * float(step_cost)) if step_cost is not None else None
    return out


def exact_add_distribution(
    item: Item,
    side: str | None = None,
    grade: str = "normal",
    bias_tag: str | None = None,
    quality: float = 0.0,
    homogenise: bool = False,
    family_exemption: bool = True,
    blocked_families: set[str] | list[str] | None = None,
    side_split: bool = False,
) -> list[dict[str, Any]]:
    """Exact probability distribution over every rollable `(side, family, tier)`."""
    if homogenise:
        warnings.warn(
            "exact_add_distribution(homogenise=True): Omen of Homogenising Exaltation/Coronation "
            "was removed from PoE 2 drop pools in Patch 0.4; modeling legacy behavior only.",
            UserWarning,
            stacklevel=2,
        )
    min_ilvl = CURRENCY_MIN_ILVL.get(grade, 0)
    if min_ilvl > 0 and item.ilvl < min_ilvl:
        return []
    bias = catalyst_factor(quality) if (bias_tag and quality > 0) else 1.0
    blocked = set(blocked_families) if blocked_families else None
    cands = item.roll_candidates(
        side=side,
        min_ilvl=min_ilvl,
        bias_tag=bias_tag,
        bias_factor=bias,
        homogenise=homogenise,
        family_exemption=family_exemption,
        blocked_families=blocked,
        side_split=side_split,
    )
    tot = sum(w for _, _, _, w in cands)
    if tot <= 0:
        return []
    out = []
    for s, fam, t, w in cands:
        out.append({
            "side": s,
            "family": fam["family"],
            "tier": t[0],
            "ilvl": t[1],
            "lo": t[2],
            "hi": t[3],
            "text": fam["text"],
            "tags": list(fam.get("tags", [])),
            "weight": w,
            "prob": w / tot,
        })
    return out


def exact_double_exalt_hit_prob(
    item: Item,
    is_hit_fn: Any,
    side: str | None = None,
    grade: str = "normal",
    bias_tag: str | None = None,
    quality: float = 0.0,
    family_exemption: bool = True,
    blocked_families: set[str] | list[str] | None = None,
    side_split: bool = False,
) -> float:
    """Exact probability of hitting >= 1 target in 2 sequential draws without replacement
    (`Omen of Greater Exaltation`).

    Accounts for family mutual exclusion after draw 1, prefix/suffix slot saturation
    (filling the last open prefix forces draw 2 onto suffixes and vice versa), optional
    50/50 `side_split`, Catalyst weighting, and Minimum Modifier Level rules.
    """
    open_p = item.open_slots("prefix") if side in (None, "prefix") else 0
    open_s = item.open_slots("suffix") if side in (None, "suffix") else 0
    if open_p + open_s <= 0:
        return 0.0

    min_ilvl = CURRENCY_MIN_ILVL.get(grade, 0)
    if min_ilvl > 0 and item.ilvl < min_ilvl:
        return 0.0
    bias = catalyst_factor(quality) if (bias_tag and quality > 0) else 1.0
    blocked = set(blocked_families) if blocked_families else None

    fam_total: dict[str, dict[str, float]] = {"prefix": {}, "suffix": {}}
    fam_hit: dict[str, dict[str, float]] = {"prefix": {}, "suffix": {}}

    for s, open_cnt in (("prefix", open_p), ("suffix", open_s)):
        if open_cnt <= 0:
            continue
        for fam, t, w in item.candidates(
            s,
            min_ilvl=min_ilvl,
            bias_tag=bias_tag,
            bias_factor=bias,
            family_exemption=family_exemption,
            blocked_families=blocked,
        ):
            if w <= 0:
                continue
            fn = fam["family"]
            fam_total[s][fn] = fam_total[s].get(fn, 0.0) + w
            entry = {
                "side": s,
                "family": fn,
                "tier": t[0],
                "ilvl": t[1],
                "lo": t[2],
                "hi": t[3],
                "text": fam["text"],
                "tags": list(fam.get("tags", [])),
                "weight": w,
            }
            if is_hit_fn(entry):
                fam_hit[s][fn] = fam_hit[s].get(fn, 0.0) + w

    wp = sum(fam_total["prefix"].values())
    ws = sum(fam_total["suffix"].values())
    hp = sum(fam_hit["prefix"].values())
    hs = sum(fam_hit["suffix"].values())
    if wp + ws <= 0:
        return 0.0

    use_split_1 = side_split and side is None and open_p > 0 and open_s > 0 and wp > 0 and ws > 0
    if use_split_1:
        p_hit1 = 0.5 * (hp / wp) + 0.5 * (hs / ws)
    else:
        p_hit1 = (hp + hs) / (wp + ws)

    if open_p + open_s == 1:
        return max(0.0, min(1.0, p_hit1))

    p_hit2_total = 0.0
    for s in ("prefix", "suffix"):
        side_w = wp if s == "prefix" else ws
        if side_w <= 0:
            continue
        for fn, f_tot in fam_total[s].items():
            f_miss = f_tot - fam_hit[s].get(fn, 0.0)
            if f_miss <= 0:
                continue
            if use_split_1:
                p_miss1 = 0.5 * (f_miss / side_w)
            else:
                p_miss1 = f_miss / (wp + ws)

            rem_open_p = open_p - (1 if s == "prefix" else 0)
            rem_open_s = open_s - (1 if s == "suffix" else 0)
            rem_wp = (wp - fam_total["prefix"].get(fn, 0.0)) if rem_open_p > 0 else 0.0
            rem_ws = (ws - fam_total["suffix"].get(fn, 0.0)) if rem_open_s > 0 else 0.0
            rem_hp = (hp - fam_hit["prefix"].get(fn, 0.0)) if rem_open_p > 0 else 0.0
            rem_hs = (hs - fam_hit["suffix"].get(fn, 0.0)) if rem_open_s > 0 else 0.0

            if side_split and side is None and rem_open_p > 0 and rem_open_s > 0 and rem_wp > 0 and rem_ws > 0:
                p_hit2 = 0.5 * (rem_hp / rem_wp) + 0.5 * (rem_hs / rem_ws)
            elif rem_wp + rem_ws > 0:
                p_hit2 = (rem_hp + rem_hs) / (rem_wp + rem_ws)
            else:
                p_hit2 = 0.0

            p_hit2_total += p_miss1 * p_hit2

    return max(0.0, min(1.0, p_hit1 + p_hit2_total))


def exact_desecrate_hit_prob(
    entries: list[dict[str, Any]],
    is_hit_fn: Any,
    k: int = 3,
    echoes: int = 0,
) -> float:
    """Exact probability of seeing >= 1 hit in `k` distinct-family weighted draws
    without replacement, plus `echoes` full Abyssal Echoes rerolls.

    Because PoE 2 draws 3 distinct modifier families sequentially without replacement
    (removing all tiers of a chosen family after each draw), we aggregate by family
    and compute P(miss all k draws) = sum over ordered k-tuples of distinct miss
    families — exact, zero Monte Carlo noise!
    """
    fam_total: dict[str, float] = {}
    fam_hit: dict[str, float] = {}
    for e in entries:
        fam = e["family"]
        w = float(e["weight"])
        if w <= 0:
            continue
        fam_total[fam] = fam_total.get(fam, 0.0) + w
        if is_hit_fn(e):
            fam_hit[fam] = fam_hit.get(fam, 0.0) + w

    total_w = sum(fam_total.values())
    if total_w <= 0 or sum(fam_hit.values()) <= 0.0:
        return 0.0

    fams = list(fam_total.keys())
    n_fams = len(fams)
    draws = min(k, n_fams)

    # Exact P(no hit in `draws` sequential draws without family replacement)
    # A draw from family f misses iff we pick a non-hit tier of f: weight = fam_total[f] - fam_hit[f].
    # After picking family f, its ENTIRE family weight fam_total[f] is removed from the denominator.
    miss_w = [fam_total[f] - fam_hit.get(f, 0.0) for f in fams]
    tot_w = [fam_total[f] for f in fams]

    # Fast exact computation for k <= 3 (n_fams is typically 4..20 on a ring side)
    if draws == 1:
        p_miss = sum(miss_w) / total_w
    elif draws == 2:
        p_miss = 0.0
        for i in range(n_fams):
            if miss_w[i] <= 0:
                continue
            rem1 = total_w - tot_w[i]
            if rem1 <= 0:
                continue
            p1 = miss_w[i] / total_w
            sum_j = sum(miss_w[j] for j in range(n_fams) if j != i)
            p_miss += p1 * (sum_j / rem1)
    else:
        # draws == 3: O(n^2) using precomputed sum of miss weights!
        sum_miss_all = sum(miss_w)
        p_miss = 0.0
        for i in range(n_fams):
            if miss_w[i] <= 0:
                continue
            rem1 = total_w - tot_w[i]
            if rem1 <= 0:
                continue
            p1 = miss_w[i] / total_w
            for j in range(n_fams):
                if j == i or miss_w[j] <= 0:
                    continue
                rem2 = rem1 - tot_w[j]
                if rem2 <= 0:
                    continue
                p2 = miss_w[j] / rem1
                sum_k = sum_miss_all - miss_w[i] - miss_w[j]
                if sum_k > 0:
                    p_miss += p1 * p2 * (sum_k / rem2)

    p_hit_one = max(0.0, min(1.0, 1.0 - p_miss))
    if p_hit_one < 1e-12:
        return 0.0
    p_final = 1.0 - (1.0 - p_hit_one) ** (1 + echoes)
    return 0.0 if p_final < 1e-12 else p_final


def _catalyst_fill_cost(item: Item, cat_name: str, prices: dict[str, float], target_q: int | None = None) -> float:
    q_cap = target_q if target_q is not None else item.max_quality
    uses = math.ceil(q_cap / catalyst_expected_gain(item.ilvl))
    return uses * float(prices.get(cat_name, 10.0))


def compute_block_summary(
    item: Item,
    target_families: list[str],
    max_tier: int,
    blocked_families: set[str] | list[str],
    side: str | None = None,
    grade: str = "normal",
    side_split: bool = False,
) -> dict[str, Any]:
    """Compute exact mod-blocking weight removed and `% gain` in base Exalt hit odds."""
    tset = set(target_families)
    bset = {f.strip() for f in blocked_families if f and f.strip()}

    def _is_hit(d: dict[str, Any]) -> bool:
        if d["family"] not in tset:
            return False
        return max_tier <= 0 or d["tier"] <= 0 or d["tier"] <= max_tier

    dist_unblocked = exact_add_distribution(item, side=side, grade=grade, side_split=side_split)
    dist_blocked = exact_add_distribution(
        item, side=side, grade=grade, blocked_families=bset, side_split=side_split
    )

    unblocked_w = sum(d["weight"] for d in dist_unblocked)
    blocked_w = sum(d["weight"] for d in dist_blocked)
    weight_removed = max(0.0, unblocked_w - blocked_w)
    p_unblocked = sum(d["prob"] for d in dist_unblocked if _is_hit(d))
    p_blocked = sum(d["prob"] for d in dist_blocked if _is_hit(d))
    gain_pct = ((p_blocked - p_unblocked) / p_unblocked * 100.0) if p_unblocked > 0 else 0.0

    return {
        "blocked_families": sorted(bset),
        "grade": grade,
        "side": side,
        "side_split": side_split,
        "unblocked_weight": unblocked_w,
        "blocked_weight": blocked_w,
        "weight_removed": weight_removed,
        "unblocked_prob": p_unblocked,
        "blocked_prob": p_blocked,
        "gain_pct": gain_pct,
    }


_ABYSSAL_LORD_OMENS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("ulaman", ("Omen of the Sovereign", "Omen of Sovereign Necromancy")),
    ("amanamu", ("Omen of the Liege", "Omen of Liege Necromancy")),
    ("kurgal", ("Omen of the Blackblooded", "Omen of Blackblooded Necromancy")),
)


def _lookup_price(prices: dict[str, float], names: tuple[str, ...], default: float) -> float:
    for nm in names:
        if nm in prices:
            return float(prices[nm])
    return float(default)


def _best_tier(fam: dict[str, Any]) -> list[Any]:
    """Return the best (lowest tier number, tie-broken by highest ilvl) tier row."""
    return min(fam["tiers"], key=lambda t: (t[0], -t[1]))


def _worst_tier(fam: dict[str, Any]) -> list[Any]:
    """Return the worst (highest tier number, tie-broken by lowest ilvl) tier row."""
    return max(fam["tiers"], key=lambda t: (t[0], -t[1]))


def _slot_craft_rules(base_name: str) -> tuple[bool, str, str, bool]:
    """Infer PoE2 1.0 `(allow_catalysts, preserved_bone, ancient_bone, allow_lord_omens)` from item base/slot.

    - Rings & Amulets: Breach Catalysts allowed; Collarbone; Abyssal Lord Omens allowed.
    - Belts: NO Catalysts; Collarbone; Abyssal Lord Omens allowed.
    - Armour / Focus / Shields: NO Catalysts; Rib; NO Abyssal Lord Omens.
    - Weapons / Quivers: NO Catalysts; Jawbone; Abyssal Lord Omens allowed.
    """
    b = (base_name or "").lower()
    if any(k in b for k in ("ring", "amulet")):
        return True, "Preserved Collarbone", "Ancient Collarbone", True
    if any(k in b for k in ("belt", "sash")):
        return False, "Preserved Collarbone", "Ancient Collarbone", True
    if any(k in b for k in (
        "helmet", "helm", "tiara", "circlet", "crown", "hood", "mask",
        "boots", "sandal", "greaves", "slipper", "shoes",
        "gloves", "cuff", "gauntlet", "wrap", "mitts",
        "body", "armour", "robe", "raiment", "regalia", "vestment", "coat", "plate", "brigandine", "tunic", "garb",
        "focus", "foci", "shield", "buckler", "targe",
    )):
        return False, "Preserved Rib", "Ancient Rib", False
    if any(k in b for k in (
        "wand", "sceptre", "staff", "bow", "crossbow", "mace", "sword", "axe",
        "dagger", "claw", "quarterstaff", "spear", "flail", "quiver", "weapon",
    )):
        return False, "Preserved Jawbone", "Ancient Jawbone", True
    # Default for synthetic ring-pool unit tests with custom base names
    return True, "Preserved Collarbone", "Ancient Collarbone", True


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
                    echo_cost = 0.0
                    if echoes > 0:
                        p0 = exact_desecrate_hit_prob(entries, _is_hit, k=3, echoes=0)
                        # Expected Echoes spent = (1 - p0) * price(Echoes)
                        echo_cost = (1.0 - p0) * float(prices.get("Omen of Abyssal Echoes", 110.0))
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
                    echo_cost = (1.0 - p0) * float(prices.get("Omen of Abyssal Echoes", 110.0)) if echoes else 0.0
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


def find_ilvl_sweetspot(
    pool: Pool,
    target_families: list[str],
    *,
    base: str | None = None,
    max_tier: int = 1,
    side: str | None = None,
    grade: str = "normal",
    min_ilvl: int = 1,
    max_ilvl: int = 84,
    side_split: bool = False,
    blocked_families: set[str] | list[str] | None = None,
    family_exemption: bool = True,
) -> dict[str, Any]:
    """Sweep item levels to find the optimal `ilvl` maximizing hit probability while
    avoiding unnecessary high-weight mod-pool dilution ("dilution traps").

    Works on any `Pool` (bundled rings or Craft of Exile 2 ingested slots).
    """
    targets = [t.strip() for t in target_families if t and t.strip()]
    if not targets:
        raise ValueError("find_ilvl_sweetspot requires at least one target family.")
    if min_ilvl < 1:
        raise ValueError(f"min_ilvl must be >= 1, got {min_ilvl}.")
    if max_ilvl < min_ilvl:
        raise ValueError(f"max_ilvl ({max_ilvl}) must be >= min_ilvl ({min_ilvl}).")

    # Resolve target families and infer side when not explicitly specified
    target_sides: set[str] = set()
    absolute_unlock_ilvl: int | None = None
    for fam_name in targets:
        f_side, fam_dict = pool.find_family(fam_name)
        target_sides.add(f_side)
        for t in fam_dict["tiers"]:
            tier_rank, req_ilvl, _, _, w = t
            if w <= 0:
                continue
            if max_tier <= 0 or tier_rank <= max_tier:
                if absolute_unlock_ilvl is None or req_ilvl < absolute_unlock_ilvl:
                    absolute_unlock_ilvl = int(req_ilvl)

    if side is not None:
        eval_side: str | None = side
    elif len(target_sides) == 1:
        eval_side = next(iter(target_sides))
    else:
        eval_side = None

    base_name = base or (next(iter(pool.bases.keys())) if pool.bases else "Gold Ring")
    tset = set(targets)
    bset = {f.strip() for f in (blocked_families or ()) if f and f.strip()} or None

    def _is_hit(d: dict[str, Any]) -> bool:
        if d["family"] not in tset:
            return False
        return max_tier <= 0 or d["tier"] <= 0 or d["tier"] <= max_tier

    def _eval_at(lvl: int) -> tuple[float, float, float, list[dict[str, Any]]]:
        it = Item(base_name, lvl, pool)
        it.rarity = "rare"
        dist = exact_add_distribution(
            it,
            side=eval_side,
            grade=grade,
            family_exemption=family_exemption,
            blocked_families=bset,
            side_split=side_split,
        )
        p_hit = sum(d["prob"] for d in dist if _is_hit(d))
        tot_w = sum(d["weight"] for d in dist)
        hit_w = sum(d["weight"] for d in dist if _is_hit(d))
        return p_hit, tot_w, hit_w, dist

    # Sweep [min_ilvl .. max_ilvl]
    per_lvl: dict[int, tuple[float, float, float, list[dict[str, Any]]]] = {}
    breakpoints: list[dict[str, Any]] = []
    prev_keys: set[tuple[str, str, int]] | None = None
    unlock_in_range: int | None = None

    for lvl in range(min_ilvl, max_ilvl + 1):
        p_hit, tot_w, hit_w, dist = _eval_at(lvl)
        per_lvl[lvl] = (p_hit, tot_w, hit_w, dist)
        if p_hit > 0 and unlock_in_range is None:
            unlock_in_range = lvl

        cur_keys = {(d["side"], d["family"], d["tier"]) for d in dist}
        if unlock_in_range is not None:
            if prev_keys is None or cur_keys != prev_keys:
                added_non_hit = [
                    d for d in dist
                    if (prev_keys is None or (d["side"], d["family"], d["tier"]) not in prev_keys)
                    and not _is_hit(d)
                ]
                newly_unlocked_fams = sorted({d["family"] for d in added_non_hit}) if prev_keys is not None else []
                newly_unlocked_w = sum(d["weight"] for d in added_non_hit) if prev_keys is not None else 0.0
                breakpoints.append({
                    "ilvl": lvl,
                    "hit_prob": p_hit,
                    "expected_tries": (1.0 / p_hit) if p_hit > 0 else None,
                    "total_weight": tot_w,
                    "target_weight": hit_w,
                    "newly_unlocked_families": newly_unlocked_fams,
                    "newly_unlocked_dilution_weight": newly_unlocked_w,
                })
        prev_keys = cur_keys

    if unlock_in_range is None:
        hint = (
            f" (lowest matching tier unlocks at ilvl {absolute_unlock_ilvl})"
            if absolute_unlock_ilvl is not None
            else ""
        )
        raise ValueError(
            f"Target families {targets} (max_tier={max_tier}) have 0% hit rate across "
            f"ilvl {min_ilvl}..{max_ilvl}{hint}."
        )

    # Pick ilvl with highest hit probability (ties broken by lowest ilvl)
    optimal_ilvl = max(
        range(unlock_in_range, max_ilvl + 1),
        key=lambda lvl: (round(per_lvl[lvl][0], 12), -lvl),
    )
    opt_p, opt_tot_w, opt_hit_w, opt_dist = per_lvl[optimal_ilvl]

    # Reference benchmarks at ilvl 82 and ilvl 84
    p82 = per_lvl[82][0] if 82 in per_lvl else _eval_at(82)[0]
    p84 = per_lvl[84][0] if 84 in per_lvl else _eval_at(84)[0]
    gain_vs_82_pct = ((opt_p - p82) / p82 * 100.0) if p82 > 0 else None
    gain_vs_84_pct = ((opt_p - p84) / p84 * 100.0) if p84 > 0 else None

    # Identify dilution traps: non-hit family weight added between optimal_ilvl and max_ilvl
    _, _, _, max_dist = per_lvl[max_ilvl]
    opt_fam_w: dict[tuple[str, str], float] = {}
    opt_fam_tiers: dict[tuple[str, str], set[int]] = {}
    for d in opt_dist:
        if _is_hit(d):
            continue
        k = (d["side"], d["family"])
        opt_fam_w[k] = opt_fam_w.get(k, 0.0) + d["weight"]
        opt_fam_tiers.setdefault(k, set()).add(d["tier"])

    max_fam_w: dict[tuple[str, str], float] = {}
    max_fam_tiers: dict[tuple[str, str], dict[int, int]] = {}
    max_fam_text: dict[tuple[str, str], str] = {}
    for d in max_dist:
        if _is_hit(d):
            continue
        k = (d["side"], d["family"])
        max_fam_w[k] = max_fam_w.get(k, 0.0) + d["weight"]
        max_fam_tiers.setdefault(k, {})[d["tier"]] = d["ilvl"]
        max_fam_text[k] = d["text"]

    dilution_traps: list[dict[str, Any]] = []
    for k, w_max in max_fam_w.items():
        w_opt = opt_fam_w.get(k, 0.0)
        avoided_w = w_max - w_opt
        if avoided_w <= 1e-9:
            continue
        opt_t = opt_fam_tiers.get(k, set())
        added_tiers = {t: lvl for t, lvl in max_fam_tiers[k].items() if t not in opt_t}
        first_trap_ilvl = min(added_tiers.values()) if added_tiers else optimal_ilvl + 1
        dilution_traps.append({
            "family": k[1],
            "side": k[0],
            "text": max_fam_text[k],
            "unlock_ilvl": first_trap_ilvl,
            "avoided_weight": avoided_w,
            "tiers_avoided": len(added_tiers) if added_tiers else 1,
        })
    dilution_traps.sort(key=lambda tr: (-tr["avoided_weight"], tr["unlock_ilvl"], tr["family"]))

    return {
        "base": base_name,
        "targets": targets,
        "max_tier": max_tier,
        "side": eval_side,
        "grade": grade,
        "min_ilvl": min_ilvl,
        "max_ilvl": max_ilvl,
        "unlock_ilvl": unlock_in_range,
        "optimal_ilvl": optimal_ilvl,
        "optimal_hit_prob": opt_p,
        "optimal_expected_tries": 1.0 / opt_p,
        "optimal_total_weight": opt_tot_w,
        "optimal_target_weight": opt_hit_w,
        "ilvl82_hit_prob": p82,
        "ilvl84_hit_prob": p84,
        "gain_vs_ilvl82_pct": gain_vs_82_pct,
        "gain_vs_ilvl84_pct": gain_vs_84_pct,
        "dilution_traps": dilution_traps,
        "breakpoints": breakpoints,
    }


# --- Exact Single-Craft MDP Optimal-Policy Solver ----------------------------
# Abstract state tuple:
#   (rarity_int, hit_mask, junk_p, junk_s, desec_state)
# where:
#   rarity_int: 1 = magic, 2 = rare
#   hit_mask: bitmask over TargetMod slots (bit i = 1 if target i is present)
#   junk_p / junk_s: count of non-target prefixes / suffixes
#   desec_state: 0 = none, 1 = desecrated is a junk mod, 2 = desecrated is a target hit
MdpState = tuple[int, int, int, int, int]


def _make_representative_item(
    base: str,
    ilvl: int,
    pool: Pool,
    targets: list[TargetMod],
    state: MdpState,
) -> Item:
    rarity_int, hit_mask, junk_p, junk_s, desec_state = state
    it = Item(base, ilvl, pool)
    it.rarity = "magic" if rarity_int == 1 else "rare"
    used: set[str] = set()
    for i, tm in enumerate(targets):
        if hit_mask & (1 << i):
            fam_name = tm.families[0]
            used.add(fam_name)
            try:
                side, fam = pool.find_family(fam_name)
                t = _best_tier(fam)
                it.mods.append(Mod(fam_name, side, t[0], t[1], t[3], fam["text"], fam.get("tags", []),
                                   desecrated=(desec_state == 2 and i == len(targets) - 1)))
            except KeyError:
                it.mods.append(Mod(fam_name, tm.side, 1, 65, 1, fam_name, pool.family_tags(fam_name),
                                   desecrated=(desec_state == 2)))

    # Fill representative junk mods so family exclusion count matches reality
    for side_name, count in (("prefix", junk_p), ("suffix", junk_s)):
        added = 0
        for fam in pool[side_name + "es"]:
            if added >= count:
                break
            fn = fam["family"]
            if fn in used or any(fn in tm.families for tm in targets):
                continue
            used.add(fn)
            t = _worst_tier(fam)
            it.mods.append(Mod(fn, side_name, t[0], t[1], t[2], fam["text"], fam.get("tags", []),
                               desecrated=(desec_state == 1 and added == count - 1)))
            added += 1
    return it


def solve_mdp(
    spec: dict[str, Any],
    pool: Pool,
    prices: dict[str, float],
    mc_rollouts: int = 10000,
    seed: int = 42,
) -> dict[str, Any]:
    """Solve a single-craft target as an exact finite-state Markov Decision Process.

    Spec format:
    {
      "name": "...",
      "base": "Gold Ring",
      "ilvl": 82,
      "base_cost": 540,
      "start_rarity": "magic",        # or "rare"
      "start_hits": [0, 1],           # indices into targets already on the bought base
      "buy_price": 4000,              # optional: compare craft V* vs buying finished item
      "targets": [
        {"label": "T1-2 Flat Phys", "side": "prefix", "families": ["phys_att"], "max_tier": 2},
        {"label": "T1-2 Ele Flat",  "side": "prefix", "families": ["ltng_att","cold_att","fire_att"], "max_tier": 2},
        {"label": "T1-2 Res/AllRes","side": "suffix", "families": ["all_res","fire_res","cold_res","ltng_res"], "max_tier": 2},
        {"label": "Rarity",         "side": "suffix", "families": ["rarity_s"], "max_tier": 1}
      ],
      "allow_essences": ["Greater Essence of Opulence"],
      "allow_catalysts": true,
      "allow_desecrate": true,
      "allow_annul": true,
      "allow_omen_of_light": true
    }
    """
    base = spec.get("base", "Gold Ring")
    ilvl = int(spec.get("ilvl", 82))
    base_cost = float(spec.get("base_cost", 0.0))
    lich_weight = float(spec.get("lich_weight", DEFAULT_LICH_WEIGHT))

    targets = [
        TargetMod(
            label=t["label"],
            side=t["side"],
            families=tuple(t["families"]),
            max_tier=int(t.get("max_tier", 2)),
            allow_desecrated=bool(t.get("allow_desecrated", True)),
            allow_essence=bool(t.get("allow_essence", True)),
        )
        for t in spec["targets"]
    ]
    n_t = len(targets)
    goal_mask = (1 << n_t) - 1
    base_info = pool.bases.get(base, {})
    max_p = int(base_info.get("max_prefix", 3))
    max_s = int(base_info.get("max_suffix", 3))

    start_rarity = 1 if spec.get("start_rarity", "magic") == "magic" else 2
    start_mask = 0
    for idx in spec.get("start_hits", []):
        start_mask |= (1 << int(idx))
    start_state: MdpState = (
        start_rarity,
        start_mask,
        int(spec.get("start_junk_p", 0)),
        int(spec.get("start_junk_s", 0)),
        int(spec.get("start_desec", 0)),
    )

    slot_allow_cat, preserved_bone, _ancient_bone, _allow_lord_omens = _slot_craft_rules(base)
    bone_short = preserved_bone.split()[-1]
    allow_catalysts = bool(spec.get("allow_catalysts", True)) and slot_allow_cat
    allow_desecrate = bool(spec.get("allow_desecrate", True))
    allow_annul = bool(spec.get("allow_annul", True))
    allow_light = bool(spec.get("allow_omen_of_light", True))
    allow_essences = list(spec.get("allow_essences", []))

    def _hit_counts(mask: int) -> tuple[int, int]:
        hp = sum(1 for i, t in enumerate(targets) if (mask & (1 << i)) and t.side == "prefix")
        hs = sum(1 for i, t in enumerate(targets) if (mask & (1 << i)) and t.side == "suffix")
        return hp, hs

    def _enumerate_states() -> list[MdpState]:
        states: list[MdpState] = []
        for mask in range(1 << n_t):
            hp, hs = _hit_counts(mask)
            if hp > max_p or hs > max_s:
                continue
            # Magic states
            if hp <= 1 and hs <= 1:
                for jp in range(0, 2 - hp):
                    for js in range(0, 2 - hs):
                        states.append((1, mask, jp, js, 0))
            # Rare states
            for jp in range(0, max_p - hp + 1):
                for js in range(0, max_s - hs + 1):
                    for ds in (0, 1, 2):
                        if ds == 1 and (jp + js) == 0:
                            continue
                        if ds == 2 and mask == 0:
                            continue
                        states.append((2, mask, jp, js, ds))
        return states

    states = _enumerate_states()
    if start_state not in states:
        states.append(start_state)

    # Precompute transitions for every non-goal state
    transitions: dict[MdpState, list[tuple[str, float, list[tuple[MdpState, float]]]]] = {}

    for st in states:
        rarity_int, hit_mask, jp, js, ds = st
        if hit_mask == goal_mask:
            transitions[st] = []
            continue

        hp, hs = _hit_counts(hit_mask)
        cur_p, cur_s = hp + jp, hs + js
        actions: list[tuple[str, float, list[tuple[MdpState, float]]]] = []

        # Always allow Restart (toss / buy fresh starting base) except at start_state itself
        if st != start_state and base_cost > 0:
            actions.append(("Restart (buy new base)", base_cost, [(start_state, 1.0)]))

        rep = _make_representative_item(base, ilvl, pool, targets, st)

        # Helper to map an add-mod distribution into next-state probabilities
        def _add_dist_to_trans(
            dist: list[dict[str, Any]],
            new_rarity: int,
            new_ds: int = ds,
        ) -> list[tuple[MdpState, float]]:
            agg: dict[MdpState, float] = {}
            for d in dist:
                matched_i = None
                for i, tm in enumerate(targets):
                    if not (hit_mask & (1 << i)) and tm.side == d["side"] and tm.matches(d["family"], d["tier"]):
                        matched_i = i
                        break
                if matched_i is not None:
                    nxt = (new_rarity, hit_mask | (1 << matched_i), jp, js, new_ds)
                else:
                    nxt = (
                        new_rarity,
                        hit_mask,
                        jp + (1 if d["side"] == "prefix" else 0),
                        js + (1 if d["side"] == "suffix" else 0),
                        new_ds,
                    )
                agg[nxt] = agg.get(nxt, 0.0) + d["prob"]
            return list(agg.items())

        # --- Magic actions ---
        if rarity_int == 1:
            # 1. Augment if < 2 mods (Greater Augment = min_ilvl 44, Perfect Augment = min_ilvl 70)
            if cur_p + cur_s < 2:
                for grade, name in (("normal", "Orb of Augmentation"), ("greater_magic", "Greater Orb of Augmentation")):
                    dist = exact_add_distribution(rep, side=None, grade=grade)
                    if dist:
                        actions.append((name, float(prices.get(name, 1.0)), _add_dist_to_trans(dist, 1)))
                if "Perfect Orb of Augmentation" in prices:
                    dist = exact_add_distribution(rep, side=None, grade="perfect_magic")
                    if dist:
                        actions.append(("Perfect Orb of Augmentation", float(prices["Perfect Orb of Augmentation"]), _add_dist_to_trans(dist, 1)))
            # 2. Regal -> Rare
            for grade, name in (("normal", "Regal Orb"), ("perfect", "Perfect Regal Orb")):
                rep_r = rep.clone()
                rep_r.rarity = "rare"
                dist = exact_add_distribution(rep_r, side=None, grade=grade)
                if dist:
                    actions.append((name, float(prices.get(name, 1.2)), _add_dist_to_trans(dist, 2)))
            # 3. Greater Essences (Magic -> Rare deterministic target hit)
            for ename in allow_essences:
                e = pool.essences.get(ename)
                if not e or e.get("replaces", False):
                    continue
                eside = e["side"]
                efam = e["family"]
                if efam in rep.families():
                    continue
                matched_i = None
                for i, tm in enumerate(targets):
                    if not (hit_mask & (1 << i)) and tm.allow_essence and tm.side == eside and efam in tm.families:
                        matched_i = i
                        break
                if matched_i is not None:
                    nxt = (2, hit_mask | (1 << matched_i), jp, js, 0)
                    actions.append((ename, float(prices.get(ename, 50.0)), [(nxt, 1.0)]))

        # --- Rare actions ---
        else:
            open_p = max_p - cur_p
            open_s = max_s - cur_s
            need_p = any(not (hit_mask & (1 << i)) and t.side == "prefix" for i, t in enumerate(targets))
            need_s = any(not (hit_mask & (1 << i)) and t.side == "suffix" for i, t in enumerate(targets))

            # 1. Exalt variants (Normal / Greater / Perfect) x optional side omen x optional Catalysing Exalt
            if open_p > 0 or open_s > 0:
                side_choices: list[str | None] = [None]
                if open_p > 0 and open_s > 0:
                    if need_p:
                        side_choices.append("prefix")
                    if need_s:
                        side_choices.append("suffix")

                # Determine relevant catalyst tags for remaining targets
                rel_tags: set[str] = set()
                if allow_catalysts:
                    for i, tm in enumerate(targets):
                        if not (hit_mask & (1 << i)):
                            for fn in tm.families:
                                rel_tags.update(pool.family_tags(fn))

                for grade, orb_name in (
                    ("normal", "Exalted Orb"),
                    ("greater", "Greater Exalted Orb"),
                    ("perfect", "Perfect Exalted Orb"),
                ):
                    orb_cost = float(prices.get(orb_name, 1.0))
                    for s in side_choices:
                        if s == "prefix" and open_p <= 0:
                            continue
                        if s == "suffix" and open_s <= 0:
                            continue
                        omen_cost = 0.0
                        s_lbl = ""
                        if s and open_p > 0 and open_s > 0:
                            oname = "Omen of Sinistral Exaltation" if s == "prefix" else "Omen of Dextral Exaltation"
                            omen_cost = float(prices.get(oname, 5.0))
                            s_lbl = f" + {'Sinistral' if s == 'prefix' else 'Dextral'}"

                        dist = exact_add_distribution(rep, side=s, grade=grade)
                        if dist:
                            actions.append((f"{orb_name}{s_lbl}", orb_cost + omen_cost, _add_dist_to_trans(dist, 2)))

                        if allow_catalysts and rel_tags:
                            cat_omen_cost = float(prices.get("Omen of Catalysing Exaltation", 16.0))
                            for cat_name, tag in CATALYST_TAG_MAP.items():
                                if tag not in rel_tags:
                                    continue
                                cat_cost = _catalyst_fill_cost(rep, cat_name, prices)
                                dist_c = exact_add_distribution(
                                    rep, side=s, grade=grade, bias_tag=tag, quality=float(rep.max_quality)
                                )
                                if dist_c:
                                    actions.append((
                                        f"{cat_name} + Catalysing + {orb_name}{s_lbl}",
                                        orb_cost + omen_cost + cat_omen_cost + cat_cost,
                                        _add_dist_to_trans(dist_c, 2),
                                    ))

            # 2. Desecration (if not yet desecrated and an open needed slot exists)
            if allow_desecrate and ds == 0:
                for s, need, open_cnt in (("prefix", need_p, open_p), ("suffix", need_s, open_s)):
                    if not need or open_cnt <= 0:
                        continue
                    omen_cost = 0.0
                    s_lbl = ""
                    if open_p > 0 and open_s > 0:
                        oname = "Omen of Sinistral Necromancy" if s == "prefix" else "Omen of Dextral Necromancy"
                        omen_cost = float(prices.get(oname, 1.5))
                        s_lbl = f" + {'Sinistral' if s == 'prefix' else 'Dextral'} Necro"

                    needed_targets = [
                        (i, tm) for i, tm in enumerate(targets)
                        if not (hit_mask & (1 << i)) and tm.side == s and tm.allow_desecrated
                    ]
                    if not needed_targets:
                        continue

                    entries = rep.desecrated_candidates(
                        side=s, poolname=None, include_normal=True, lich_weight=lich_weight
                    )
                    for echoes in (0, 1):
                        # Probability of hitting ANY remaining target on this side
                        def _hit_any(e: dict[str, Any]) -> bool:
                            return any(tm.matches(e["family"], e["tier"]) for _, tm in needed_targets)

                        p0 = exact_desecrate_hit_prob(entries, _hit_any, k=3, echoes=0)
                        p_hit = exact_desecrate_hit_prob(entries, _hit_any, k=3, echoes=echoes)
                        if p_hit <= 0:
                            continue
                        # Split p_hit proportionally among needed targets on this side
                        per_t = []
                        for i, tm in needed_targets:
                            pi = exact_desecrate_hit_prob(entries, lambda e, tm=tm: tm.matches(e["family"], e["tier"]), k=3, echoes=0)
                            per_t.append((i, max(1e-9, pi)))
                        sum_pi = sum(w for _, w in per_t)
                        trans: list[tuple[MdpState, float]] = []
                        for i, w in per_t:
                            trans.append(((2, hit_mask | (1 << i), jp, js, 2), p_hit * (w / sum_pi)))
                        if p_hit < 1.0:
                            nxt_miss = (
                                2, hit_mask,
                                jp + (1 if s == "prefix" else 0),
                                js + (1 if s == "suffix" else 0),
                                1,
                            )
                            trans.append((nxt_miss, 1.0 - p_hit))
                        echo_cost = (1.0 - p0) * float(prices.get("Omen of Abyssal Echoes", 110.0)) if echoes else 0.0
                        cost = float(prices.get(preserved_bone, 195.0)) + omen_cost + echo_cost
                        actions.append((
                            f"{bone_short} ({s}){s_lbl}" + (" + Echoes" if echoes else ""),
                            cost,
                            trans,
                        ))

            # 3. Omen of Light + Annul (deterministic removal of a junk desecrated mod!)
            if allow_light and ds == 1 and (jp + js) > 0:
                cost = float(prices.get("Omen of Light", 1000.0)) + float(prices.get("Orb of Annulment", 165.0))
                # If we know which side has junk, remove 1 junk from there (prefer side blocking a target)
                if jp > 0 and (need_p or js == 0):
                    actions.append(("Omen of Light + Annul", cost, [((2, hit_mask, jp - 1, js, 0), 1.0)]))
                elif js > 0:
                    actions.append(("Omen of Light + Annul", cost, [((2, hit_mask, jp, js - 1, 0), 1.0)]))

            # 4. Plain Orb of Annulment (only worth considering if we have >= 1 junk mod and >= 1 hit)
            if allow_annul and (jp + js) > 0 and (cur_p + cur_s) > 0:
                total_m = cur_p + cur_s
                ann_cost = float(prices.get("Orb of Annulment", 165.0))
                agg_a: dict[MdpState, float] = {}
                if jp > 0:
                    nds = 0 if (ds == 1 and js == 0 and jp == 1) else ds
                    nxt = (2, hit_mask, jp - 1, js, nds)
                    agg_a[nxt] = agg_a.get(nxt, 0.0) + jp / total_m
                if js > 0:
                    nds = 0 if (ds == 1 and jp == 0 and js == 1) else ds
                    nxt = (2, hit_mask, jp, js - 1, nds)
                    agg_a[nxt] = agg_a.get(nxt, 0.0) + js / total_m
                for i in range(n_t):
                    if hit_mask & (1 << i):
                        nxt = (2, hit_mask & ~(1 << i), jp, js, 0 if ds == 2 else ds)
                        agg_a[nxt] = agg_a.get(nxt, 0.0) + 1.0 / total_m
                actions.append(("Orb of Annulment", ann_cost, list(agg_a.items())))

        transitions[st] = actions

    # --- Exact Value Iteration ---
    INF = 1e15
    V: dict[MdpState, float] = {st: (0.0 if st[1] == goal_mask else INF) for st in states}
    policy: dict[MdpState, tuple[str, float, list[tuple[MdpState, float]]]] = {}

    for _ in range(400):
        max_delta = 0.0
        for st in states:
            if st[1] == goal_mask:
                continue
            best_v = INF
            best_act = None
            for act in transitions[st]:
                name, cost, trans = act
                val = cost + sum(p * V.get(nxt, INF) for nxt, p in trans)
                if val < best_v:
                    best_v = val
                    best_act = act
            if best_act is not None and best_v < INF:
                delta = abs(best_v - V[st])
                if delta > max_delta:
                    max_delta = delta
                V[st] = best_v
                policy[st] = best_act
        if max_delta < 1e-4:
            break

    # Total expected cost includes the initial base_cost
    v_start = base_cost + V[start_state]

    # Collect reachable policy states via BFS from start_state
    reachable: list[MdpState] = []
    seen = {start_state}
    queue = [start_state]
    while queue:
        cur = queue.pop(0)
        reachable.append(cur)
        if cur in policy:
            for nxt, p in policy[cur][2]:
                if p > 1e-6 and nxt not in seen:
                    seen.add(nxt)
                    queue.append(nxt)

    # Monte Carlo rollout of the solved optimal policy for single-craft cost distribution
    rollout_costs: list[float] = []
    if V[start_state] < INF and mc_rollouts > 0:
        rng = random.Random(seed)
        for _ in range(mc_rollouts):
            cur = start_state
            spent = base_cost
            steps = 0
            while cur[1] != goal_mask and steps < 500:
                act = policy.get(cur)
                if act is None:
                    spent = INF
                    break
                _, cost, trans = act
                spent += cost
                r = rng.random()
                acc = 0.0
                nxt_chosen = trans[-1][0]
                for nxt, p in trans:
                    acc += p
                    if r <= acc:
                        nxt_chosen = nxt
                        break
                cur = nxt_chosen
                steps += 1
            if spent < INF:
                rollout_costs.append(spent)

    def _pct(xs: list[float], p: float) -> float:
        if not xs:
            return 0.0
        s = sorted(xs)
        k = (len(s) - 1) * p / 100.0
        lo, hi = int(k), min(int(k) + 1, len(s) - 1)
        return s[lo] + (s[hi] - s[lo]) * (k - lo)

    def _fmt_state(st: MdpState) -> str:
        r_i, mask, jp, js, ds = st
        r_s = "Magic" if r_i == 1 else "Rare"
        hits = [targets[i].label for i in range(n_t) if mask & (1 << i)]
        h_s = " + ".join(hits) if hits else "0 hits"
        j_s = f"junk {jp}P/{js}S" if (jp or js) else "clean"
        d_s = {0: "", 1: " [desec:junk]", 2: " [desec:hit]"}[ds]
        return f"{r_s} | {h_s} | {j_s}{d_s}"

    policy_rows = []
    for st in reachable:
        if st[1] == goal_mask or st not in policy:
            continue
        aname, acost, trans = policy[st]
        p_progress = sum(p for nxt, p in trans if bin(nxt[1]).count("1") > bin(st[1]).count("1"))
        policy_rows.append({
            "state": _fmt_state(st),
            "action": aname,
            "step_cost_ex": acost,
            "p_progress": p_progress,
            "expected_remaining_ex": V[st],
        })

    return {
        "name": spec.get("name", "Single Craft MDP"),
        "base": base,
        "ilvl": ilvl,
        "base_cost_ex": base_cost,
        "expected_cost_ex": v_start,
        "buy_price_ex": spec.get("buy_price"),
        "mc_mean_ex": sum(rollout_costs) / len(rollout_costs) if rollout_costs else v_start,
        "mc_p10_ex": _pct(rollout_costs, 10),
        "mc_p50_ex": _pct(rollout_costs, 50),
        "mc_p90_ex": _pct(rollout_costs, 90),
        "mc_p95_ex": _pct(rollout_costs, 95),
        "policy": policy_rows,
        "div_ex": float(prices.get("Divine Orb", 270.0)),
    }
