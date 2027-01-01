"""Normal/Magic Transmutation and Patch 0.5/1.0 Orb of Alchemy transitions for the MDP solver."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .model import CURRENCY_MIN_ILVL, Item
from .odds import exact_add_distribution

MdpState = tuple[int, int, int, int, int]
Transitions = list[tuple[MdpState, float]]
Action = tuple[str, float, Transitions]

_TRANSMUTE_GRADES: tuple[tuple[str, str, int], ...] = (
    ("greater_magic", "Greater Orb of Transmutation", CURRENCY_MIN_ILVL["greater_magic"]),
    ("perfect_magic", "Perfect Orb of Transmutation", CURRENCY_MIN_ILVL["perfect_magic"]),
)


@dataclass(frozen=True)
class _SideEntry:
    """One mod-group entry on a single affix side with exact target-match outcome weights."""

    group_bits: int
    total_weight: float
    outcomes: tuple[tuple[int, float], ...]


def _dist_signature(dist: list[dict[str, Any]]) -> tuple[tuple[str, str, int, float], ...]:
    """Canonical signature of a single-add distribution to detect grade-induced pool changes."""
    return tuple((d["side"], d["family"], d["tier"], round(float(d["prob"]), 12)) for d in dist)


def transmute_actions(builder: Any, rep: Item, state: MdpState) -> list[Action]:
    """Normal -> Magic Transmutation actions (Normal, plus Greater/Perfect when eligible and useful or priced)."""
    if rep.corrupted or state[0] != 0:
        return []
    magic = rep.clone()
    magic.rarity = "magic"
    base_dist = exact_add_distribution(magic, grade="normal")
    if not base_dist:
        return []

    actions = builder._add_action(magic, "Orb of Transmutation", builder.price("Orb of Transmutation"), base_dist, state, 1)
    base_sig = _dist_signature(base_dist)
    for grade, name, min_ilvl in _TRANSMUTE_GRADES:
        if rep.ilvl < min_ilvl:
            continue
        dist = exact_add_distribution(magic, grade=grade)
        if not dist:
            continue
        if name in builder.price.prices or _dist_signature(dist) != base_sig:
            actions += builder._add_action(magic, name, builder.price(name), dist, state, 1)
    return actions


def _apply_outcome(hit_mask: int, junk: int, match_mask: int) -> tuple[int, int]:
    """Assign a rolled mod's `match_mask` to the first unfilled target bit, or count it as junk."""
    needed = match_mask & ~hit_mask
    if needed:
        return hit_mask | (needed & -needed), junk
    return hit_mask, junk + 1


def _build_side_pool(builder: Any, blank: Item, side: str) -> tuple[list[_SideEntry], list[tuple[float, int]]]:
    """Partition eligible rollable mods on `side` into group-tracked special entries and weight-bucketed junk."""
    grouped_outcomes: dict[tuple[str, ...], dict[int, float]] = {}
    grouped_total: dict[tuple[str, ...], float] = {}
    targets = [(i, tm) for i, tm in enumerate(builder.targets) if tm.side == side]

    for fam, tier_row, weight in blank.candidates(side, min_ilvl=0):
        w = float(weight)
        if w <= 0.0:
            continue
        fn = fam["family"]
        gkey = tuple(sorted(builder.pool.groups_of(fn)))
        tier = tier_row[0]
        match_mask = sum(1 << i for i, tm in targets if tm.matches(fn, tier))
        outcomes = grouped_outcomes.setdefault(gkey, {})
        outcomes[match_mask] = outcomes.get(match_mask, 0.0) + w
        grouped_total[gkey] = grouped_total.get(gkey, 0.0) + w

    group_freq: dict[str, int] = {}
    for gkey in grouped_total:
        for group_name in gkey:
            group_freq[group_name] = group_freq.get(group_name, 0) + 1

    special_keys: list[tuple[str, ...]] = []
    junk_counts: dict[float, int] = {}
    for gkey in sorted(grouped_total):
        outcomes = grouped_outcomes[gkey]
        has_target = any(mm != 0 for mm in outcomes)
        has_group_overlap = len(gkey) > 1 or any(group_freq[g] > 1 for g in gkey)
        if has_target or has_group_overlap:
            special_keys.append(gkey)
        else:
            w = grouped_total[gkey]
            junk_counts[w] = junk_counts.get(w, 0) + 1

    group_bit: dict[str, int] = {}
    for gkey in special_keys:
        for group_name in gkey:
            if group_name not in group_bit:
                group_bit[group_name] = 1 << len(group_bit)

    special = [
        _SideEntry(
            group_bits=sum(group_bit[g] for g in gkey),
            total_weight=grouped_total[gkey],
            outcomes=tuple(sorted(grouped_outcomes[gkey].items())),
        )
        for gkey in special_keys
    ]
    return special, sorted(junk_counts.items())


def _remaining_pool(
    special: list[_SideEntry],
    junk_buckets: list[tuple[float, int]],
    used_groups: int,
    junk_taken: tuple[int, ...],
) -> tuple[list[_SideEntry], float, float]:
    """Return `(eligible_special, remaining_junk_weight, remaining_total_weight)`."""
    elig = [e for e in special if (e.group_bits & used_groups) == 0]
    sp_w = sum(e.total_weight for e in elig)
    junk_w = sum((bcnt - junk_taken.count(bi)) * bw for bi, (bw, bcnt) in enumerate(junk_buckets))
    return elig, junk_w, sp_w + junk_w


def _draw_side_distribution(
    special: list[_SideEntry],
    junk_buckets: list[tuple[float, int]],
    draws: int,
) -> dict[tuple[int, int], float]:
    """Exact without-replacement distribution over `(hit_mask, junk_count)` after `draws` rolls on one side."""
    if draws <= 0:
        return {(0, 0): 1.0}

    result: dict[tuple[int, int], float] = {}
    layer: dict[tuple[int, int, int, tuple[int, ...]], float] = {(0, 0, 0, ()): 1.0}

    for _ in range(draws - 1):
        next_layer: dict[tuple[int, int, int, tuple[int, ...]], float] = {}
        for (hit_mask, junk, used_groups, junk_taken), prob in layer.items():
            elig, _junk_w, rem_w = _remaining_pool(special, junk_buckets, used_groups, junk_taken)
            if rem_w <= 0.0:
                result[(hit_mask, junk)] = result.get((hit_mask, junk), 0.0) + prob
                continue
            for entry in elig:
                new_used = used_groups | entry.group_bits
                for mm, w in entry.outcomes:
                    nm, nj = _apply_outcome(hit_mask, junk, mm)
                    key = (nm, nj, new_used, junk_taken)
                    next_layer[key] = next_layer.get(key, 0.0) + prob * (w / rem_w)
            for bi, (bw, bcnt) in enumerate(junk_buckets):
                rem_cnt = bcnt - junk_taken.count(bi)
                if rem_cnt <= 0:
                    continue
                new_jt = tuple(sorted((*junk_taken, bi)))
                key = (hit_mask, junk + 1, used_groups, new_jt)
                next_layer[key] = next_layer.get(key, 0.0) + prob * (rem_cnt * bw / rem_w)
        layer = next_layer

    for (hit_mask, junk, used_groups, junk_taken), prob in layer.items():
        elig, rem_junk_w, rem_w = _remaining_pool(special, junk_buckets, used_groups, junk_taken)
        if rem_w <= 0.0:
            result[(hit_mask, junk)] = result.get((hit_mask, junk), 0.0) + prob
            continue
        for entry in elig:
            for mm, w in entry.outcomes:
                nm, nj = _apply_outcome(hit_mask, junk, mm)
                result[(nm, nj)] = result.get((nm, nj), 0.0) + prob * (w / rem_w)
        if rem_junk_w > 0.0:
            result[(hit_mask, junk + 1)] = result.get((hit_mask, junk + 1), 0.0) + prob * (rem_junk_w / rem_w)

    return result


def _alchemy_counts(max_p: int, max_s: int, side: str | None) -> tuple[int, int]:
    """Prefix and suffix roll counts for 4-mod Rare Alchemy, bounded by `(max_p, max_s)`."""
    total = min(4, max_p + max_s)
    if side == "prefix":
        n_p = min(max_p, total)
        return n_p, min(max_s, total - n_p)
    if side == "suffix":
        n_s = min(max_s, total)
        return min(max_p, total - n_s), n_s
    n_p = min(2, max_p)
    n_s = min(2, max_s)
    rem = total - n_p - n_s
    if rem > 0:
        add_p = min(rem, max_p - n_p)
        n_p += add_p
        n_s += min(rem - add_p, max_s - n_s)
    return n_p, n_s


def _alchemy_transitions(
    builder: Any,
    max_p: int,
    max_s: int,
    side: str | None,
) -> tuple[Transitions, set[str]]:
    """Memoized exact 4-mod Rare transition distribution for `(max_p, max_s, side)`."""
    memo: dict[tuple[int, int, str | None], tuple[Transitions, set[str]]] = getattr(builder, "_alchemy_memo", {})
    if not hasattr(builder, "_alchemy_memo"):
        builder._alchemy_memo = memo
    key = (max_p, max_s, side)
    if key in memo:
        return memo[key]

    blank = Item(builder.base, builder.ilvl, builder.pool)
    blank.rarity = "rare"
    p_special, p_junk = _build_side_pool(builder, blank, "prefix")
    s_special, s_junk = _build_side_pool(builder, blank, "suffix")
    if not (p_special or p_junk or s_special or s_junk):
        memo[key] = ([], set())
        return [], set()

    n_p, n_s = _alchemy_counts(max_p, max_s, side)
    p_dist = _draw_side_distribution(p_special, p_junk, n_p)
    s_dist = _draw_side_distribution(s_special, s_junk, n_s)

    agg: dict[MdpState, float] = {}
    for (mp, jp), pp in p_dist.items():
        if pp <= 0.0:
            continue
        for (ms, js), ps in s_dist.items():
            prob = pp * ps
            if prob <= 0.0:
                continue
            st: MdpState = (2, mp | ms, jp, js, 0)
            agg[st] = agg.get(st, 0.0) + prob

    out = (sorted(agg.items()), blank.estimates())
    memo[key] = out
    return out


def alchemy_actions(builder: Any, rep: Item, state: MdpState) -> list[Action]:
    """Patch 0.5/1.0 Orb of Alchemy actions on uncorrupted Normal or Magic states -> 4-mod Rare."""
    if rep.corrupted or state[0] not in (0, 1):
        return []
    max_p, max_s = builder.max_p, builder.max_s
    alc_cost = builder.price("Orb of Alchemy")

    variants: list[tuple[str | None, str, float]] = [(None, "Orb of Alchemy", alc_cost)]
    if max_p > 2 and "Omen of Sinistral Alchemy" in builder.price.prices:
        variants.append(("prefix", "Orb of Alchemy + Sinistral Alchemy", alc_cost + builder.price("Omen of Sinistral Alchemy")))
    if max_s > 2 and "Omen of Dextral Alchemy" in builder.price.prices:
        variants.append(("suffix", "Orb of Alchemy + Dextral Alchemy", alc_cost + builder.price("Omen of Dextral Alchemy")))

    actions: list[Action] = []
    for side, name, cost in variants:
        trans, ests = _alchemy_transitions(builder, max_p, max_s, side)
        if not trans:
            continue
        builder.estimates[state, name] = set(ests)
        actions.append((name, cost, trans))
    return actions
