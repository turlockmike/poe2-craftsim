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
from dataclasses import dataclass
from typing import Any

from .model import (
    CATALYST_TAG_MAP,
    CURRENCY_MIN_ILVL,
    DEFAULT_LICH_WEIGHT,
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


def exact_add_distribution(
    item: Item,
    side: str | None = None,
    grade: str = "normal",
    bias_tag: str | None = None,
    quality: float = 0.0,
    homogenise: bool = False,
    family_exemption: bool = True,
) -> list[dict[str, Any]]:
    """Exact probability distribution over every rollable `(side, family, tier)`."""
    min_ilvl = CURRENCY_MIN_ILVL.get(grade, 0)
    bias = catalyst_factor(quality) if (bias_tag and quality > 0) else 1.0
    cands = item.roll_candidates(
        side=side,
        min_ilvl=min_ilvl,
        bias_tag=bias_tag,
        bias_factor=bias,
        homogenise=homogenise,
        family_exemption=family_exemption,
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
    if total_w <= 0:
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
    return 1.0 - (1.0 - p_hit_one) ** (1 + echoes)


def _catalyst_fill_cost(item: Item, cat_name: str, prices: dict[str, float], target_q: int | None = None) -> float:
    q_cap = target_q if target_q is not None else item.max_quality
    uses = math.ceil(q_cap / catalyst_expected_gain(item.ilvl))
    return uses * float(prices.get(cat_name, 10.0))


def compare_next_actions(
    item: Item,
    target_families: list[str],
    max_tier: int,
    prices: dict[str, float],
    side: str | None = None,
    lich_weight: float = DEFAULT_LICH_WEIGHT,
) -> list[dict[str, Any]]:
    """Exact comparison of every candidate next orb/omen/catalyst on `item`."""
    tset = set(target_families)

    def _is_hit(d: dict[str, Any]) -> bool:
        if d["family"] not in tset:
            return False
        return max_tier <= 0 or d["tier"] <= 0 or d["tier"] <= max_tier

    results: list[dict[str, Any]] = []

    # 1. Exalt variants (normal, greater, perfect) x optional side omen
    if item.rarity == "rare" and (item.open_side("prefix") or item.open_side("suffix")):
        side_opts = [side] if side else [None]
        if side is None:
            if item.open_side("prefix") and item.open_side("suffix"):
                side_opts = [None, "prefix", "suffix"]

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

                dist = exact_add_distribution(item, side=s, grade=grade)
                p = sum(d["prob"] for d in dist if _is_hit(d))
                cost = orb_cost + omen_cost
                if p > 0:
                    results.append({
                        "action": f"{orb_name}{label_side}",
                        "prob": p,
                        "cost_ex": cost,
                        "ev_cost_to_hit_ex": cost / p,
                        "top_hits": sorted([d for d in dist if _is_hit(d)], key=lambda x: -x["prob"])[:4],
                    })

                # Also test Catalysing Exaltation for every catalyst whose tag appears on a target family
                target_tags = set()
                for fam in tset:
                    target_tags.update(item.pool.family_tags(fam))
                cat_omen_cost = float(prices.get("Omen of Catalysing Exaltation", 16.0))
                for cat_name, tag in CATALYST_TAG_MAP.items():
                    if tag not in target_tags:
                        continue
                    cat_fill = _catalyst_fill_cost(item, cat_name, prices)
                    dist_c = exact_add_distribution(
                        item, side=s, grade=grade, bias_tag=tag, quality=float(item.max_quality)
                    )
                    pc = sum(d["prob"] for d in dist_c if _is_hit(d))
                    cc = orb_cost + omen_cost + cat_omen_cost + cat_fill
                    if pc > p + 1e-6:
                        results.append({
                            "action": f"{cat_name} ({item.max_quality}%) + Catalysing + {orb_name}{label_side}",
                            "prob": pc,
                            "cost_ex": cc,
                            "ev_cost_to_hit_ex": cc / pc,
                            "top_hits": sorted([d for d in dist_c if _is_hit(d)], key=lambda x: -x["prob"])[:4],
                        })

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

            for bone, min_ilvl in (
                ("Preserved Collarbone", 0),
                ("Ancient Collarbone", CURRENCY_MIN_ILVL["ancient_bone"]),
            ):
                entries = item.desecrated_candidates(
                    side=s, poolname=None, include_normal=True,
                    lich_weight=lich_weight, min_ilvl=min_ilvl,
                )
                for echoes in (0, 1):
                    p = exact_desecrate_hit_prob(entries, _is_hit, k=3, echoes=echoes)
                    if p <= 0:
                        continue
                    echo_cost = 0.0
                    if echoes > 0:
                        p0 = exact_desecrate_hit_prob(entries, _is_hit, k=3, echoes=0)
                        # Expected Echoes spent = (1 - p0) * price(Echoes)
                        echo_cost = (1.0 - p0) * float(prices.get("Omen of Abyssal Echoes", 110.0))
                    cost = float(prices.get(bone, 195.0)) + omen_cost + echo_cost
                    results.append({
                        "action": f"{bone} ({s}){label_side}" + (" + Echoes" if echoes else ""),
                        "prob": p,
                        "cost_ex": cost,
                        "ev_cost_to_hit_ex": cost / p,
                        "top_hits": [],
                    })

            # Faction omens if any target is a Lich mod
            for poolname, omen_name in (
                ("ulaman", "Omen of Sovereign Necromancy"),
                ("amanamu", "Omen of Liege Necromancy"),
                ("kurgal", "Omen of Blackblooded Necromancy"),
            ):
                entries = item.desecrated_candidates(side=s, poolname=poolname, include_normal=False)
                p0 = exact_desecrate_hit_prob(entries, _is_hit, k=3, echoes=0)
                if p0 <= 0:
                    continue
                for echoes in (0, 1):
                    p = exact_desecrate_hit_prob(entries, _is_hit, k=3, echoes=echoes)
                    echo_cost = (1.0 - p0) * float(prices.get("Omen of Abyssal Echoes", 110.0)) if echoes else 0.0
                    cost = float(prices.get("Preserved Collarbone", 195.0)) + omen_cost + float(prices.get(omen_name, 1.5)) + echo_cost
                    results.append({
                        "action": f"Collarbone + {poolname.title()} Omen ({s}){label_side}" + (" + Echoes" if echoes else ""),
                        "prob": p,
                        "cost_ex": cost,
                        "ev_cost_to_hit_ex": cost / p,
                        "top_hits": [],
                    })

    results.sort(key=lambda r: r["ev_cost_to_hit_ex"])
    return results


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
                t = fam["tiers"][-1]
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
            t = fam["tiers"][0]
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

    allow_catalysts = bool(spec.get("allow_catalysts", True))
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
            # 1. Augment if < 2 mods
            if cur_p + cur_s < 2:
                for grade, name in (("normal", "Orb of Augmentation"), ("greater", "Greater Orb of Augmentation")):
                    dist = exact_add_distribution(rep, side=None, grade=grade)
                    if dist:
                        actions.append((name, float(prices.get(name, 1.0)), _add_dist_to_trans(dist, 1)))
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
                        cost = float(prices.get("Preserved Collarbone", 195.0)) + omen_cost + echo_cost
                        actions.append((
                            f"Collarbone ({s}){s_lbl}" + (" + Echoes" if echoes else ""),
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
