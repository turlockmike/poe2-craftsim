"""Exact single-step hit probabilities: Exalt, double Exalt, Desecration and blocked mods."""
from __future__ import annotations

import math
import warnings
from dataclasses import dataclass
from typing import Any

from .model import (
    CURRENCY_MIN_ILVL,
    Item,
    catalyst_expected_gain,
    catalyst_factor,
    classify_item_slot,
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

    Accounts for mod-group mutual exclusion after draw 1, prefix/suffix slot saturation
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
            fn = fam.get("group") or fam["family"]
            fam_total[s][fn] = fam_total[s].get(fn, 0.0) + w
            entry = {
                "side": s,
                "family": fam["family"],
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

    Because PoE 2 draws 3 modifiers from distinct mod groups sequentially without replacement
    (removing the whole group, i.e. every tier, after each draw), we aggregate by group
    and compute P(miss all k draws) = sum over ordered k-tuples of distinct miss
    families — exact, zero Monte Carlo noise!
    """
    fam_total: dict[str, float] = {}
    fam_hit: dict[str, float] = {}
    for e in entries:
        fam = e.get("group") or e["family"]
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
    """Infer PoE2 1.0.1 `(allow_catalysts, preserved_bone, ancient_bone, allow_lord_omens)` from item base/slot.

    - Rings & Amulets: Breach Catalysts allowed; Collarbone; Abyssal Lord Omens allowed.
    - Belts: NO Catalysts; Collarbone; Abyssal Lord Omens allowed.
    - Armour / Focus / Shields / Bucklers: NO Catalysts; Rib; NO Abyssal Lord Omens.
    - Weapons (incl. Swords, Traps, Daggers, Sceptres) & Quivers: NO Catalysts; Jawbone;
      Abyssal Lord Omens allowed (1.0.1 fixed Swords, Traps, and Daggers).
    """
    slot = classify_item_slot(base_name)
    if slot in ("ring", "amulet"):
        return True, "Preserved Collarbone", "Ancient Collarbone", True
    if slot == "belt":
        return False, "Preserved Collarbone", "Ancient Collarbone", True
    if slot in ("helmet", "boots", "gloves", "body_armour", "focus", "shield", "buckler"):
        return False, "Preserved Rib", "Ancient Rib", False
    if slot in ("weapon", "quiver"):
        return False, "Preserved Jawbone", "Ancient Jawbone", True
    if slot == "jewel":
        return False, "Preserved Cranium", "Ancient Cranium", False
    # Default for synthetic ring-pool unit tests with custom base names
    return True, "Preserved Collarbone", "Ancient Collarbone", True
