"""Finds the item level where a target mod is cheapest to hit."""
from __future__ import annotations

from typing import Any

from .model import (
    Item,
    Pool,
)
from .odds import (
    exact_add_distribution,
)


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
        "estimates": sorted(
            ({"hidden_weights"} if pool.has_hidden_weights else set())
            | ({"side_split" if side_split else "side_by_weight"} if eval_side is None else set())
        ),
        "breakpoints": breakpoints,
    }
