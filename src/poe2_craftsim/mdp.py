"""Exact Bellman solver: the cheapest crafting policy for a single target item, checked by rollout."""
from __future__ import annotations

import random
from collections import deque
from dataclasses import dataclass
from operator import itemgetter, mul
from typing import Any

from .estimates import PriceList
from .model import (
    CATALYST_TAG_MAP,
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
)
from .well import Well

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


@dataclass(frozen=True)
class _Recovery:
    """What giving up on an item costs: buy a new base, less whatever the old item is still worth."""
    base_cost: float
    recycle: bool
    corrupted: bool
    bailout: float
    partial_hit_resale: dict[int, float] | dict[str, float] | float | None

    @classmethod
    def from_spec(
        cls,
        spec: dict[str, Any],
        recycle_3_to_1: bool | None,
        bailout_value: float | None,
        partial_hit_resale: dict[int, float] | dict[str, float] | float | None,
        corrupted: bool | None,
    ) -> _Recovery:
        """Read the recovery rules from the target spec; arguments that are given win over it."""
        bailout = float(spec.get("bailout_value", 0.0)) if bailout_value is None else float(bailout_value)
        if bailout < 0.0:
            raise ValueError(f"bailout_value must be non-negative, got {bailout!r}")
        return cls(
            base_cost=float(spec.get("base_cost", 0.0)),
            recycle=bool(spec.get("recycle_3_to_1", False)) if recycle_3_to_1 is None else bool(recycle_3_to_1),
            corrupted=bool(spec.get("corrupted", False)) if corrupted is None else bool(corrupted),
            bailout=bailout,
            partial_hit_resale=spec.get("partial_hit_resale") if partial_hit_resale is None else partial_hit_resale,
        )

    def resale_for(self, hit_mask: int) -> float:
        """Trade value of an item that has only some of its targets."""
        table = self.partial_hit_resale
        if table is None:
            return 0.0
        hits = hit_mask.bit_count()
        if isinstance(table, dict):
            value = float(table.get(hits, table.get(str(hits), 0.0)))
        else:
            value = float(table) if hits > 0 else 0.0
        if value < 0.0:
            raise ValueError(f"partial_hit_resale must be non-negative, got {value!r}")
        return value

    def value(self, partial_hit_resale: float = 0.0) -> float:
        """The best of selling the item and putting it on the Reforging Bench."""
        return effective_bailout_value(
            self.base_cost,
            bailout_value=self.bailout,
            recycle_3_to_1=self.recycle,
            corrupted=self.corrupted,
            partial_hit_resale=partial_hit_resale,
        )

    def _reforge_cost(self) -> float:
        return effective_restart_cost_with_3_to_1(self.base_cost, recycle_3_to_1=self.recycle, corrupted=self.corrupted)

    def restart_action(self, hit_mask: int, start: MdpState) -> Action:
        resale_here = self.resale_for(hit_mask)
        resale = max(self.bailout, resale_here)
        recovered = self.value(resale_here)
        cost = self._reforge_cost() if resale == 0.0 else self.base_cost - recovered
        if recovered <= 0.0:
            label = "Restart (buy new base)"
        elif resale > 0.0 and resale >= recovered - 1e-12:
            label = "Restart (sell partial-hit bailout)"
        else:
            label = "Restart (3-to-1 reforge base)"
        return label, cost, [(start, 1.0)]

    def typical_restart_cost(self) -> float:
        """Restart cost of an item without any target on it."""
        return self._reforge_cost() if self.bailout == 0.0 else max(0.0, self.base_cost - self.value())


class _CraftProblem:
    """One target spec as a decision problem: its states, and the actions open in each state."""

    def __init__(self, spec: dict[str, Any], pool: Pool, prices: dict[str, float], recovery: _Recovery):
        self.pool = pool
        self.price = PriceList(prices)
        self.recovery = recovery
        self.base = spec.get("base", "Gold Ring")
        self.ilvl = int(spec.get("ilvl", 82))
        if "lich_weight" in spec:
            raise SystemExit("target: `lich_weight` is gone; the Well of Souls model is in estimates.py")
        self.targets = [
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
        self.goal_mask = (1 << len(self.targets)) - 1
        self.max_p, self.max_s = Item(self.base, self.ilvl, pool).max_affixes("rare")
        self.start: MdpState = (
            1 if spec.get("start_rarity", "magic") == "magic" else 2,
            sum(1 << i for i in {int(idx) for idx in spec.get("start_hits", [])}),
            int(spec.get("start_junk_p", 0)),
            int(spec.get("start_junk_s", 0)),
            int(spec.get("start_desec", 0)),
        )

        slot_allow_cat, self.bone, _ancient_bone, _allow_lord_omens = _slot_craft_rules(self.base)
        self.allow_catalysts = bool(spec.get("allow_catalysts", True)) and slot_allow_cat
        self.allow_desecrate = bool(spec.get("allow_desecrate", True))
        self.allow_annul = bool(spec.get("allow_annul", True))
        self.allow_light = bool(spec.get("allow_omen_of_light", True))
        self.allow_essences = list(spec.get("allow_essences", []))

        # Which mod is desecrated never changes what an Exalt can add, so states that differ only
        # in `desec_state` share one distribution.
        self._dist_memo: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
        self._match_memo: dict[tuple[str, str, int], int] = {}
        # Which estimates the odds of an action depend on, for the actions that need any.
        self.estimates: dict[tuple[MdpState, str], set[str]] = {}

    # --- Reading a state ---
    def hit_counts(self, hit_mask: int) -> tuple[int, int]:
        """How many prefix and suffix targets the item already has."""
        sides = [t.side for i, t in enumerate(self.targets) if hit_mask & (1 << i)]
        return sides.count("prefix"), sides.count("suffix")

    def missing(self, hit_mask: int, side: str | None = None) -> list[tuple[int, TargetMod]]:
        """`(index, target)` for every target the item still needs, optionally on one side."""
        return [(i, t) for i, t in enumerate(self.targets) if not hit_mask & (1 << i) and side in (None, t.side)]

    def open_slots(self, state: MdpState) -> tuple[int, int]:
        """Free prefix and suffix slots on a Rare item in `state`."""
        hp, hs = self.hit_counts(state[1])
        return self.max_p - hp - state[2], self.max_s - hs - state[3]

    def describe(self, state: MdpState) -> str:
        rarity, hit_mask, jp, js, ds = state
        hits = [t.label for i, t in enumerate(self.targets) if hit_mask & (1 << i)]
        return " | ".join((
            "Magic" if rarity == 1 else "Rare",
            " + ".join(hits) if hits else "0 hits",
            (f"junk {jp}P/{js}S" if (jp or js) else "clean") + ("", " [desec:junk]", " [desec:hit]")[ds],
        ))

    # --- States ---
    def states(self) -> list[MdpState]:
        states: list[MdpState] = []
        for mask in range(self.goal_mask + 1):
            hp, hs = self.hit_counts(mask)
            if hp > self.max_p or hs > self.max_s:
                continue
            # Magic states
            if hp <= 1 and hs <= 1:
                states += [(1, mask, jp, js, 0) for jp in range(2 - hp) for js in range(2 - hs)]
            # Rare states
            for jp in range(self.max_p - hp + 1):
                for js in range(self.max_s - hs + 1):
                    for ds in (0, 1, 2):
                        if ds == 1 and (jp + js) == 0:
                            continue
                        if ds == 2 and mask == 0:
                            continue
                        states.append((2, mask, jp, js, ds))
        if self.start not in states:
            states.append(self.start)
        return states

    # --- Actions ---
    def actions(self, state: MdpState) -> list[Action]:
        """Every action worth considering in `state`."""
        if state[1] == self.goal_mask:
            return []
        actions: list[Action] = []
        # Restarting (toss / 3-to-1 reforge / partial-hit bailout) is always possible, except from the start itself.
        if state != self.start and self.recovery.base_cost > 0:
            actions.append(self.recovery.restart_action(state[1], self.start))
        rep = _make_representative_item(self.base, self.ilvl, self.pool, self.targets, state)
        steps = (
            (self._augment_actions, self._regal_actions, self._essence_actions)
            if state[0] == 1
            else (self._exalt_actions, self._desecrate_actions, self._light_actions, self._annul_actions)
        )
        for step in steps:
            actions += step(rep, state)
        return actions

    def _add_action(
        self, rep: Item, name: str, cost: float, dist: list[dict[str, Any]], state: MdpState, new_rarity: int,
        estimates: tuple[str, ...] = (),
    ) -> list[Action]:
        """The action that adds one mod drawn from `dist`; nothing when no mod can be added."""
        if not dist:
            return []
        by_weight = {"side_by_weight"} if len({d["side"] for d in dist}) == 2 else set()
        self.estimates[state, name] = by_weight | rep.estimates() | set(estimates)
        return [(name, cost, _dist_to_transitions(dist, state, self.targets, new_rarity, self._match_memo))]

    def _augment_actions(self, rep: Item, state: MdpState) -> list[Action]:
        if sum(self.hit_counts(state[1])) + state[2] + state[3] >= 2:
            return []
        orbs = [("normal", "Orb of Augmentation"), ("greater_magic", "Greater Orb of Augmentation")]
        if "Perfect Orb of Augmentation" in self.price.prices:
            orbs.append(("perfect_magic", "Perfect Orb of Augmentation"))
        actions: list[Action] = []
        for grade, name in orbs:
            actions += self._add_action(rep, name, self.price(name), exact_add_distribution(rep, grade=grade), state, 1)
        return actions

    def _regal_actions(self, rep: Item, state: MdpState) -> list[Action]:
        rare = rep.clone()
        rare.rarity = "rare"
        actions: list[Action] = []
        for grade, name in (("normal", "Regal Orb"), ("perfect", "Perfect Regal Orb")):
            actions += self._add_action(rare, name, self.price(name), exact_add_distribution(rare, grade=grade), state, 2)
        return actions

    def _essence_actions(self, rep: Item, state: MdpState) -> list[Action]:
        """Essences that turn a Magic item Rare and are certain to add a missing target."""
        _, hit_mask, jp, js, _ = state
        actions: list[Action] = []
        for name in self.allow_essences:
            essence = self.pool.essences.get(name)
            if not essence or essence.get("replaces", False) or essence["family"] in rep.excluded_families():
                continue
            for i, target in self.missing(hit_mask, essence["side"]):
                if target.allow_essence and essence["family"] in target.families:
                    actions.append((name, self.price(name), [((2, hit_mask | (1 << i), jp, js, 0), 1.0)]))
                    break
        return actions

    def _exalt_dist(self, rep: Item, state: MdpState, side: str | None, grade: str, tag: str | None = None) -> list[dict[str, Any]]:
        key = (*state[:4], side, grade, tag)
        if key not in self._dist_memo:
            quality = float(rep.max_quality) if tag else 0.0
            self._dist_memo[key] = exact_add_distribution(rep, side=side, grade=grade, bias_tag=tag, quality=quality)
        return self._dist_memo[key]

    def _exalt_actions(self, rep: Item, state: MdpState) -> list[Action]:
        """Exalts (Normal / Greater / Perfect) x optional side omen x optional Catalysing Exaltation."""
        open_p, open_s = self.open_slots(state)
        if open_p <= 0 and open_s <= 0:
            return []
        missing = self.missing(state[1])
        # (side, extra cost, label): a side omen only matters while both sides are open.
        sides: list[tuple[str | None, float, str]] = [(None, 0.0, "")]
        if open_p > 0 and open_s > 0:
            for side, word in (("prefix", "Sinistral"), ("suffix", "Dextral")):
                if any(t.side == side for _, t in missing):
                    sides.append((side, self.price(f"Omen of {word} Exaltation"), f" + {word}"))

        useful_tags: set[str] = set()
        if self.allow_catalysts:
            useful_tags.update(*(self.pool.family_tags(fam) for _, t in missing for fam in t.families))
        catalysts = [(name, tag) for name, tag in CATALYST_TAG_MAP.items() if tag in useful_tags]
        omen_cost = self.price("Omen of Catalysing Exaltation")

        actions: list[Action] = []
        for grade, orb in (("normal", "Exalted Orb"), ("greater", "Greater Exalted Orb"), ("perfect", "Perfect Exalted Orb")):
            for side, side_cost, label in sides:
                cost = self.price(orb) + side_cost
                actions += self._add_action(rep, f"{orb}{label}", cost, self._exalt_dist(rep, state, side, grade), state, 2)
                for catalyst, tag in catalysts:
                    actions += self._add_action(
                        rep,
                        f"{catalyst} + Catalysing + {orb}{label}",
                        cost + omen_cost + _catalyst_fill_cost(rep, catalyst, self.price),
                        self._exalt_dist(rep, state, side, grade, tag),
                        state,
                        2,
                        ("catalyst_weight", "catalyst_gain"),
                    )
        return actions

    def _desecrate_actions(self, rep: Item, state: MdpState) -> list[Action]:
        """A bone on each eligible side that still needs a target, with and without Abyssal Echoes.

        Supports both open sides and full sides with >= 1 unfractured, revealed mod (via
        Sinistral/Dextral Necromancy replacing 1 random unfractured mod on that side).
        """
        if not self.allow_desecrate or state[4] != 0:
            return []
        open_p, open_s = self.open_slots(state)
        actions: list[Action] = []
        for side, word, open_here in (("prefix", "Sinistral", open_p), ("suffix", "Dextral", open_s)):
            wanted = [(i, t) for i, t in self.missing(state[1], side) if t.allow_desecrated]
            if not wanted:
                continue
            if open_here > 0:
                cost, label = self.price(self.bone), ""
                if open_p > 0 and open_s > 0:
                    cost += self.price(f"Omen of {word} Necromancy")
                    label = f" + {word} Necro"
                actions += self._reveal_actions(rep, state, side, wanted, cost, f"{self.bone.split()[-1]} ({side}){label}")
            else:
                cost = self.price(self.bone) + self.price(f"Omen of {word} Necromancy")
                label = f"{self.bone.split()[-1]} ({side}) + {word} Necro"
                actions += self._full_side_desecrate_actions(rep, state, side, cost, label)
        return actions

    def _full_side_desecrate_actions(
        self, rep: Item, state: MdpState, side: str, cost: float, label: str
    ) -> list[Action]:
        """Sinistral/Dextral Necromancy on a full side: removes 1 random unfractured, revealed mod
        on `side` and reveals a Desecrated mod on `side` via the Well of Souls."""
        _, hit_mask, jp, js, _ = state
        hit_indices_on_side = [
            j for j, t in enumerate(self.targets)
            if (hit_mask & (1 << j)) and t.side == side
        ]
        mod_to_hit: dict[int, int] = {}
        used_mods: set[int] = set()
        for j in hit_indices_on_side:
            t_fams = set(self.targets[j].families)
            for idx, m in enumerate(rep.mods):
                if idx not in used_mods and m.side == side and m.family in t_fams:
                    mod_to_hit[idx] = j
                    used_mods.add(idx)
                    break

        branches: list[tuple[Item, int, int, int, list[tuple[int, TargetMod]]]] = []
        for idx, m in enumerate(rep.mods):
            if m.side != side or m.fractured or m.unrevealed:
                continue
            sub = rep.clone()
            del sub.mods[idx]
            if idx in mod_to_hit:
                rem_mask = hit_mask & ~(1 << mod_to_hit[idx])
                rem_jp, rem_js = jp, js
            else:
                rem_mask = hit_mask
                rem_jp = jp - (side == "prefix")
                rem_js = js - (side == "suffix")
            wanted_after = [(i, t) for i, t in self.missing(rem_mask, side) if t.allow_desecrated]
            branches.append((sub, rem_mask, rem_jp, rem_js, wanted_after))

        if not branches:
            return []

        branch_p = 1.0 / len(branches)
        branch_data: list[
            tuple[Well, Item, int, int, int, list[tuple[int, TargetMod]], list[tuple[int, float]], float]
        ] = []
        for sub, rem_mask, rem_jp, rem_js, wanted_after in branches:
            well = Well(sub, side)
            shares = [
                (i, max(1e-9, well.hit_prob(lambda e, t=t: t.matches(e["family"], e["tier"]))))
                for i, t in wanted_after
            ]
            branch_data.append((well, sub, rem_mask, rem_jp, rem_js, wanted_after, shares, sum(w for _, w in shares)))

        actions: list[Action] = []
        for echoes in (0, 1):
            agg: dict[MdpState, float] = {}
            any_progress = False
            ests: set[str] = set()
            for well, sub, rem_mask, rem_jp, rem_js, wanted_after, shares, total_w in branch_data:
                ests |= well.estimates() | sub.estimates(well=True)
                if wanted_after and total_w > 0:
                    p_hit = well.hit_prob(
                        lambda e, _w=wanted_after: any(t.matches(e["family"], e["tier"]) for _, t in _w),
                        echoes,
                    )
                else:
                    p_hit = 0.0
                if p_hit > 0:
                    for i, w in shares:
                        nxt = (2, rem_mask | (1 << i), rem_jp, rem_js, 2)
                        if nxt[1].bit_count() > hit_mask.bit_count():
                            any_progress = True
                        agg[nxt] = agg.get(nxt, 0.0) + branch_p * p_hit * (w / total_w)
                if p_hit < 1.0:
                    miss_st = (2, rem_mask, rem_jp + (side == "prefix"), rem_js + (side == "suffix"), 1)
                    agg[miss_st] = agg.get(miss_st, 0.0) + branch_p * (1.0 - p_hit)

            if not any_progress or not agg:
                continue
            echo_cost = self.price("Omen of Abyssal Echoes") if echoes else 0.0
            name = label + (" + Echoes" if echoes else "")
            self.estimates[state, name] = ests
            actions.append((name, cost + echo_cost, list(agg.items())))
        return actions

    def _reveal_actions(
        self, rep: Item, state: MdpState, side: str, wanted: list[tuple[int, TargetMod]], cost: float, label: str
    ) -> list[Action]:
        """The Well of Souls outcomes of one bone: take a wanted mod if one is offered, else a junk mod."""
        _, hit_mask, jp, js, _ = state
        well = Well(rep, side)

        def any_wanted(e: dict[str, Any]) -> bool:
            return any(t.matches(e["family"], e["tier"]) for _, t in wanted)

        # The chance of a hit is split among the wanted targets by how likely each one is alone.
        shares = [
            (i, max(1e-9, well.hit_prob(lambda e, t=t: t.matches(e["family"], e["tier"]))))
            for i, t in wanted
        ]
        total = sum(w for _, w in shares)
        miss = (2, hit_mask, jp + (side == "prefix"), js + (side == "suffix"), 1)
        actions: list[Action] = []
        for echoes in (0, 1):
            p_hit = well.hit_prob(any_wanted, echoes)
            if p_hit <= 0:
                continue
            outcomes: Transitions = [((2, hit_mask | (1 << i), jp, js, 2), p_hit * (w / total)) for i, w in shares]
            if p_hit < 1.0:
                outcomes.append((miss, 1.0 - p_hit))
            echo_cost = self.price("Omen of Abyssal Echoes") if echoes else 0.0
            name = label + (" + Echoes" if echoes else "")
            self.estimates[state, name] = well.estimates() | rep.estimates(well=True)
            actions.append((name, cost + echo_cost, outcomes))
        return actions

    def _light_actions(self, rep: Item, state: MdpState) -> list[Action]:
        """Omen of Light + Annulment: certain to remove a junk Desecrated mod."""
        _, hit_mask, jp, js, ds = state
        if not self.allow_light or ds != 1 or jp + js <= 0:
            return []
        cost = self.price("Omen of Light") + self.price("Orb of Annulment")
        # The state does not say which side the mod is on: assume the side that blocks a target.
        on_prefix = jp > 0 and (js == 0 or bool(self.missing(hit_mask, "prefix")))
        after = (2, hit_mask, jp - on_prefix, js - (not on_prefix), 0)
        return [("Omen of Light + Annul", cost, [(after, 1.0)])] if on_prefix or js > 0 else []

    def _annul_actions(self, rep: Item, state: MdpState) -> list[Action]:
        """A plain Annulment removes any one mod; only worth it while there is junk to remove."""
        _, hit_mask, jp, js, ds = state
        if not self.allow_annul or jp + js <= 0:
            return []
        total = sum(self.hit_counts(hit_mask)) + jp + js
        outcomes: Transitions = []
        only_junk_ds = 0 if ds == 1 and jp + js == 1 else ds
        if jp > 0:
            outcomes.append(((2, hit_mask, jp - 1, js, only_junk_ds), jp / total))
        if js > 0:
            outcomes.append(((2, hit_mask, jp, js - 1, only_junk_ds), js / total))
        for i in range(len(self.targets)):
            if hit_mask & (1 << i):
                outcomes.append(((2, hit_mask & ~(1 << i), jp, js, 0 if ds == 2 else ds), 1.0 / total))
        return [("Orb of Annulment", self.price("Orb of Annulment"), outcomes)]


def _best_policy(
    states: list[MdpState],
    transitions: dict[MdpState, list[Action]],
    goal_mask: int,
) -> tuple[dict[MdpState, float], dict[MdpState, Action]]:
    """Solve the problem; if restarting pays more than it costs, solve it again with free restarts.

    A bailout above the base price would otherwise be an endless source of money.
    """
    V, policy, converged = _value_iteration_checked(states, transitions, goal_mask)
    has_profit = any(cost < 0.0 for acts in transitions.values() for _name, cost, _t in acts)
    if has_profit and (not converged or min(V.values(), default=0.0) < -1e6):
        capped = {
            st: [(name, max(0.0, cost) if name.startswith("Restart") else cost, trans) for name, cost, trans in acts]
            for st, acts in transitions.items()
        }
        V, policy, _ = _value_iteration_checked(states, capped, goal_mask)
    return V, policy


def _policy_rows(problem: _CraftProblem, V: dict[MdpState, float], policy: dict[MdpState, Action]) -> list[dict[str, Any]]:
    """The best action in every state the policy can visit, nearest to the start first."""
    rows = []
    for state in _reachable_states(problem.start, policy):
        if state[1] == problem.goal_mask or state not in policy:
            continue
        name, cost, outcomes = policy[state]
        rows.append({
            "state": problem.describe(state),
            "action": name,
            "step_cost_ex": cost,
            "p_progress": sum(p for nxt, p in outcomes if nxt[1].bit_count() > state[1].bit_count()),
            "expected_remaining_ex": V[state],
            "estimates": sorted(problem.estimates.get((state, name), ())),
        })
    return rows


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
    recovery = _Recovery.from_spec(spec, recycle_3_to_1, bailout_value, partial_hit_resale, corrupted)
    problem = _CraftProblem(spec, pool, prices, recovery)
    states = problem.states()
    transitions = {state: problem.actions(state) for state in states}
    V, policy = _best_policy(states, transitions, problem.goal_mask)

    expected_cost = recovery.base_cost + V[problem.start]
    costs: list[float] = []
    if V[problem.start] < INF and mc_rollouts > 0:
        costs = _rollout_costs(policy, problem.start, problem.goal_mask, recovery.base_cost, mc_rollouts, seed)

    policy_rows = _policy_rows(problem, V, policy)
    return {
        "name": spec.get("name", "Single Craft MDP"),
        "base": problem.base,
        "ilvl": problem.ilvl,
        "base_cost_ex": recovery.base_cost,
        "effective_restart_cost_ex": recovery.typical_restart_cost(),
        "effective_bailout_ex": recovery.value(),
        "recycle_3_to_1": recovery.recycle,
        "bailout_value_ex": recovery.bailout,
        "corrupted": recovery.corrupted,
        "expected_cost_ex": expected_cost,
        "buy_price_ex": spec.get("buy_price"),
        "mc_mean_ex": sum(costs) / len(costs) if costs else expected_cost,
        "mc_p10_ex": _percentile(costs, 10),
        "mc_p50_ex": _percentile(costs, 50),
        "mc_p90_ex": _percentile(costs, 90),
        "mc_p95_ex": _percentile(costs, 95),
        "policy": policy_rows,
        "estimates": sorted({key for row in policy_rows for key in row["estimates"]}),
        "missing_prices": sorted(problem.price.missing),
        "div_ex": problem.price("Divine Orb"),
    }
