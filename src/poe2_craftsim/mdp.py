"""Exact Bellman solver: the cheapest crafting policy for a single target item, checked by rollout."""
from __future__ import annotations

import random
from collections import deque
from operator import itemgetter, mul
from typing import Any

from .model import (
    CATALYST_TAG_MAP,
    DEFAULT_LICH_WEIGHT,
    Item,
    Mod,
    Pool,
    effective_bailout_value,
    effective_restart_cost_with_3_to_1,
)
from .odds import (
    TargetMod,
    _best_tier,
    _catalyst_fill_cost,
    _slot_craft_rules,
    _worst_tier,
    exact_add_distribution,
    exact_desecrate_hit_prob,
)

# --- Exact Single-Craft MDP Optimal-Policy Solver ----------------------------
# Abstract state tuple:
#   (rarity_int, hit_mask, junk_p, junk_s, desec_state)
# where:
#   rarity_int: 1 = magic, 2 = rare
#   hit_mask: bitmask over TargetMod slots (bit i = 1 if target i is present)
#   junk_p / junk_s: count of non-target prefixes / suffixes
#   desec_state: 0 = none, 1 = desecrated is a junk mod, 2 = desecrated is a target hit
MdpState = tuple[int, int, int, int, int]
INF = 1e15

Transitions = list[tuple[MdpState, float]]
Action = tuple[str, float, Transitions]


def _dist_to_transitions(
    dist: list[dict[str, Any]],
    state: MdpState,
    targets: list[TargetMod],
    new_rarity: int,
    match_memo: dict[tuple[str, str, int], int],
) -> Transitions:
    """Turn "which mod gets added" odds into "which state comes next" odds.

    `match_memo` remembers, for one list of targets, which targets each `(side, family, tier)` satisfies.
    """
    _, hit_mask, jp, js, ds = state
    agg: dict[int | str, float] = {}
    for d in dist:
        side = d["side"]
        key = (side, d["family"], d["tier"])
        matches = match_memo.get(key)
        if matches is None:
            matches = sum(1 << i for i, tm in enumerate(targets) if tm.side == side and tm.matches(d["family"], d["tier"]))
            match_memo[key] = matches
        needed = matches & ~hit_mask
        # The first unfilled target takes the mod (its lowest set bit); otherwise it is junk on its side.
        outcome = (needed & -needed) if needed else side
        agg[outcome] = agg.get(outcome, 0.0) + d["prob"]
    return [
        (
            (new_rarity, hit_mask, jp + (outcome == "prefix"), js + (outcome == "suffix"), ds)
            if isinstance(outcome, str)
            else (new_rarity, hit_mask | outcome, jp, js, ds),
            prob,
        )
        for outcome, prob in agg.items()
    ]


def _value_iteration_checked(
    states: list[MdpState],
    transitions: dict[MdpState, list[Action]],
    goal_mask: int,
) -> tuple[dict[MdpState, float], dict[MdpState, Action], bool]:
    """Return `(V, policy, converged)` via Bellman value iteration."""
    # Values live in a flat list, with one extra INF slot that stands for every unknown state.
    index = {st: i for i, st in enumerate(states)}
    unknown = len(states)
    values = [0.0 if st[1] == goal_mask else INF for st in states] + [INF]
    plan = []
    for i, st in enumerate(states):
        if st[1] == goal_mask:
            continue
        rows = []
        for act in transitions[st]:
            _name, cost, trans = act
            # A repeated last index makes itemgetter return a tuple even for a single outcome;
            # map() stops at the shorter list of probabilities, so the repeat is never read.
            targets = [index.get(nxt, unknown) for nxt, _p in trans]
            rows.append((cost, [p for _nxt, p in trans], itemgetter(*targets, targets[-1]), act))
        plan.append((i, st, rows))

    policy: dict[MdpState, Action] = {}
    converged = False
    for _ in range(400):
        max_delta = 0.0
        for i, st, rows in plan:
            best_v = INF
            best_act = None
            for cost, probs, next_values, act in rows:
                val = cost + sum(map(mul, probs, next_values(values)))
                if val < best_v:
                    best_v = val
                    best_act = act
            if best_act is not None and best_v < INF:
                max_delta = max(max_delta, abs(best_v - values[i]))
                values[i] = best_v
                policy[st] = best_act
        if max_delta < 1e-4:
            converged = True
            break
    return dict(zip(states, values, strict=False)), policy, converged


def _value_iteration(
    states: list[MdpState],
    transitions: dict[MdpState, list[Action]],
    goal_mask: int,
) -> tuple[dict[MdpState, float], dict[MdpState, Action]]:
    """Return the cheapest expected cost to finish from every state, and the action that achieves it."""
    V, policy, _ = _value_iteration_checked(states, transitions, goal_mask)
    return V, policy


def _reachable_states(start: MdpState, policy: dict[MdpState, Action]) -> list[MdpState]:
    """List the states the policy can actually visit, nearest to `start` first."""
    reachable: list[MdpState] = []
    seen = {start}
    queue = deque([start])
    while queue:
        cur = queue.popleft()
        reachable.append(cur)
        if cur in policy:
            for nxt, p in policy[cur][2]:
                if p > 1e-6 and nxt not in seen:
                    seen.add(nxt)
                    queue.append(nxt)
    return reachable


def _rollout_costs(
    policy: dict[MdpState, Action],
    start: MdpState,
    goal_mask: int,
    base_cost: float,
    rollouts: int,
    seed: int,
) -> list[float]:
    """Play the policy `rollouts` times and return what each finished craft cost."""
    costs: list[float] = []
    rng = random.Random(seed)
    for _ in range(rollouts):
        cur = start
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
            costs.append(spent)
    return costs


def _percentile(xs: list[float], p: float) -> float:
    if not xs:
        return 0.0
    s = sorted(xs)
    k = (len(s) - 1) * p / 100.0
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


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
    taken = pool.excluded_by(used.union(*(tm.families for tm in targets)))
    for side_name, count in (("prefix", junk_p), ("suffix", junk_s)):
        added = 0
        for fam in pool[side_name + "es"]:
            if added >= count:
                break
            fn = fam["family"]
            if fn in taken:
                continue
            taken |= pool.excluded_by({fn})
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
    recycle_3_to_1: bool | None = None,
    bailout_value: float | None = None,
    partial_hit_resale: dict[int, float] | dict[str, float] | float | None = None,
    corrupted: bool | None = None,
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
      "recycle_3_to_1": false,        # optional: 3-to-1 Reforging Bench recovery on non-corrupted bricks
      "bailout_value": 0.0,           # optional: flat off-meta resale bailout when restarting
      "partial_hit_resale": {},       # optional: {hit_count: resale_ex} or scalar for >=1 hit
      "corrupted": false,             # optional: corrupted bricks cannot use 3-to-1 Reforging Bench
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
    use_recycle = bool(spec.get("recycle_3_to_1", False)) if recycle_3_to_1 is None else bool(recycle_3_to_1)
    is_corrupted = bool(spec.get("corrupted", False)) if corrupted is None else bool(corrupted)
    base_bailout = float(spec.get("bailout_value", 0.0)) if bailout_value is None else float(bailout_value)
    phr_spec = spec.get("partial_hit_resale") if partial_hit_resale is None else partial_hit_resale
    if base_bailout < 0.0:
        raise ValueError(f"bailout_value must be non-negative, got {base_bailout!r}")

    def _state_partial_hit_resale(mask: int) -> float:
        if phr_spec is None:
            return 0.0
        hits = bin(mask).count("1")
        if isinstance(phr_spec, dict):
            val = phr_spec.get(hits, phr_spec.get(str(hits), 0.0))
            v = float(val)
        else:
            v = float(phr_spec) if hits > 0 else 0.0
        if v < 0.0:
            raise ValueError(f"partial_hit_resale must be non-negative, got {v!r}")
        return v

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

    # Which mod is desecrated never changes what an Exalt can add, so states that differ only
    # in `desec_state` share one distribution.
    dist_memo: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
    match_memo: dict[tuple[str, str, int], int] = {}

    def _add_dist(rep: Item, state: MdpState, side: str | None, grade: str, tag: str | None = None) -> list[dict[str, Any]]:
        key = (*state[:4], side, grade, tag)
        if key not in dist_memo:
            quality = float(rep.max_quality) if tag else 0.0
            dist_memo[key] = exact_add_distribution(rep, side=side, grade=grade, bias_tag=tag, quality=quality)
        return dist_memo[key]

    for st in states:
        rarity_int, hit_mask, jp, js, ds = st
        if hit_mask == goal_mask:
            transitions[st] = []
            continue

        hp, hs = _hit_counts(hit_mask)
        cur_p, cur_s = hp + jp, hs + js
        actions: list[tuple[str, float, list[tuple[MdpState, float]]]] = []

        # Always allow Restart (toss / 3-to-1 reforge / partial-hit bailout) except at start_state itself
        if st != start_state and base_cost > 0:
            st_phr = _state_partial_hit_resale(hit_mask)
            resale = max(base_bailout, st_phr)
            recovery = effective_bailout_value(
                base_cost,
                bailout_value=base_bailout,
                recycle_3_to_1=use_recycle,
                corrupted=is_corrupted,
                partial_hit_resale=st_phr,
            )
            if resale == 0.0:
                restart_cost = effective_restart_cost_with_3_to_1(
                    base_cost, recycle_3_to_1=use_recycle, corrupted=is_corrupted
                )
            else:
                restart_cost = base_cost - recovery
            if recovery <= 0.0:
                restart_lbl = "Restart (buy new base)"
            elif resale > 0.0 and resale >= recovery - 1e-12:
                restart_lbl = "Restart (sell partial-hit bailout)"
            else:
                restart_lbl = "Restart (3-to-1 reforge base)"
            actions.append((restart_lbl, restart_cost, [(start_state, 1.0)]))

        rep = _make_representative_item(base, ilvl, pool, targets, st)

        # --- Magic actions ---
        if rarity_int == 1:
            # 1. Augment if < 2 mods (Greater Augment = min_ilvl 44, Perfect Augment = min_ilvl 70)
            if cur_p + cur_s < 2:
                for grade, name in (("normal", "Orb of Augmentation"), ("greater_magic", "Greater Orb of Augmentation")):
                    dist = exact_add_distribution(rep, side=None, grade=grade)
                    if dist:
                        actions.append((name, float(prices.get(name, 1.0)), _dist_to_transitions(dist, st, targets, 1, match_memo)))
                if "Perfect Orb of Augmentation" in prices:
                    dist = exact_add_distribution(rep, side=None, grade="perfect_magic")
                    if dist:
                        actions.append(("Perfect Orb of Augmentation", float(prices["Perfect Orb of Augmentation"]), _dist_to_transitions(dist, st, targets, 1, match_memo)))
            # 2. Regal -> Rare
            for grade, name in (("normal", "Regal Orb"), ("perfect", "Perfect Regal Orb")):
                rep_r = rep.clone()
                rep_r.rarity = "rare"
                dist = exact_add_distribution(rep_r, side=None, grade=grade)
                if dist:
                    actions.append((name, float(prices.get(name, 1.2)), _dist_to_transitions(dist, st, targets, 2, match_memo)))
            # 3. Greater Essences (Magic -> Rare deterministic target hit)
            for ename in allow_essences:
                e = pool.essences.get(ename)
                if not e or e.get("replaces", False):
                    continue
                eside = e["side"]
                efam = e["family"]
                if efam in rep.excluded_families():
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

                        dist = _add_dist(rep, st, s, grade)
                        if dist:
                            actions.append((f"{orb_name}{s_lbl}", orb_cost + omen_cost, _dist_to_transitions(dist, st, targets, 2, match_memo)))

                        if allow_catalysts and rel_tags:
                            cat_omen_cost = float(prices.get("Omen of Catalysing Exaltation", 16.0))
                            for cat_name, tag in CATALYST_TAG_MAP.items():
                                if tag not in rel_tags:
                                    continue
                                cat_cost = _catalyst_fill_cost(rep, cat_name, prices)
                                dist_c = _add_dist(rep, st, s, grade, tag)
                                if dist_c:
                                    actions.append((
                                        f"{cat_name} + Catalysing + {orb_name}{s_lbl}",
                                        orb_cost + omen_cost + cat_omen_cost + cat_cost,
                                        _dist_to_transitions(dist_c, st, targets, 2, match_memo),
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
                    # Probability of hitting ANY remaining target on this side
                    def _hit_any(e: dict[str, Any], needed: list[tuple[int, TargetMod]] = needed_targets) -> bool:
                        return any(tm.matches(e["family"], e["tier"]) for _, tm in needed)

                    # Weights for splitting p_hit among the needed targets on this side
                    per_t = []
                    for i, tm in needed_targets:
                        pi = exact_desecrate_hit_prob(entries, lambda e, tm=tm: tm.matches(e["family"], e["tier"]), k=3, echoes=0)
                        per_t.append((i, max(1e-9, pi)))
                    sum_pi = sum(w for _, w in per_t)

                    for echoes in (0, 1):
                        p_hit = exact_desecrate_hit_prob(entries, _hit_any, k=3, echoes=echoes)
                        if p_hit <= 0:
                            continue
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
                        echo_cost = float(echoes) * float(prices.get("Omen of Abyssal Echoes", 110.0)) if echoes else 0.0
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

    V, policy, converged = _value_iteration_checked(states, transitions, goal_mask)
    if (not converged or min(V.values(), default=0.0) < -1e6) and any(
        cost < 0.0 for acts in transitions.values() for _name, cost, _t in acts
    ):
        for st, acts in transitions.items():
            transitions[st] = [
                (name, max(0.0, cost) if name.startswith("Restart") else cost, trans)
                for name, cost, trans in acts
            ]
        V, policy, _ = _value_iteration_checked(states, transitions, goal_mask)

    # Total expected cost includes the initial base_cost
    v_start = base_cost + V[start_state]

    reachable = _reachable_states(start_state, policy)

    rollout_costs: list[float] = []
    if V[start_state] < INF and mc_rollouts > 0:
        rollout_costs = _rollout_costs(policy, start_state, goal_mask, base_cost, mc_rollouts, seed)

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

    base_recovery = effective_bailout_value(
        base_cost, bailout_value=base_bailout, recycle_3_to_1=use_recycle, corrupted=is_corrupted
    )
    eff_restart_cost = (
        effective_restart_cost_with_3_to_1(base_cost, recycle_3_to_1=use_recycle, corrupted=is_corrupted)
        if base_bailout == 0.0
        else max(0.0, base_cost - base_recovery)
    )

    return {
        "name": spec.get("name", "Single Craft MDP"),
        "base": base,
        "ilvl": ilvl,
        "base_cost_ex": base_cost,
        "effective_restart_cost_ex": eff_restart_cost,
        "effective_bailout_ex": base_recovery,
        "recycle_3_to_1": use_recycle,
        "bailout_value_ex": base_bailout,
        "corrupted": is_corrupted,
        "expected_cost_ex": v_start,
        "buy_price_ex": spec.get("buy_price"),
        "mc_mean_ex": sum(rollout_costs) / len(rollout_costs) if rollout_costs else v_start,
        "mc_p10_ex": _percentile(rollout_costs, 10),
        "mc_p50_ex": _percentile(rollout_costs, 50),
        "mc_p90_ex": _percentile(rollout_costs, 90),
        "mc_p95_ex": _percentile(rollout_costs, 95),
        "policy": policy_rows,
        "div_ex": float(prices.get("Divine Orb", 270.0)),
    }
