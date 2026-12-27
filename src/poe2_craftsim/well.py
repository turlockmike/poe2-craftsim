"""The Well of Souls: which 3 mods it offers after a bone, as exact odds and as random draws.

The offer is drawn one mod at a time, by weight, and never holds two mods that share a mod group:

- With a Lord omen: that Lord's mods first, then ordinary mods if the Lord has fewer than 3 (`lord_fill`).
- Without one: 1 Desecrated-only mod for certain, each other choice is one 8% of the time (`well_split`),
  and the rest are ordinary mods at their usual weight.
- When one kind runs out, the other kind fills the offer. Below item level 65, or where a slot has no
  Desecrated-only mods, every choice is therefore an ordinary mod and nothing is estimated.
"""
from __future__ import annotations

import random
from collections.abc import Callable
from typing import Any

from .estimates import EXTRA_EXCLUSIVE_CHANCE
from .model import Item, mod_groups

CHOICES = 3
Entry = dict[str, Any]


class _DrawPool:
    """Weighted mods summed per set of mod groups, so a draw can skip the groups already taken."""

    def __init__(self, entries: list[Entry], is_hit: Callable[[Entry], bool]):
        sums: dict[frozenset[str], list[float]] = {}
        for e in entries:
            weight = float(e["weight"])
            if weight > 0:
                row = sums.setdefault(mod_groups(e), [0.0, 0.0])
                row[0 if is_hit(e) else 1] += weight
        self.rows = [(groups, hit, miss) for groups, (hit, miss) in sums.items()]
        self.hit = sum(hit for _, hit, _ in self.rows)
        self.miss = sum(miss for _, _, miss in self.rows)
        self._by_group: dict[str, set[int]] = {}
        for i, (groups, _, _) in enumerate(self.rows):
            for g in groups:
                self._by_group.setdefault(g, set()).add(i)

    def left(self, taken: frozenset[str]) -> tuple[set[int], float, float]:
        """`(rows gone, hit weight left, missed weight left)` once every group in `taken` is used up."""
        gone: set[int] = set().union(*(self._by_group.get(g, ()) for g in taken))
        if len(gone) == len(self.rows):
            return gone, 0.0, 0.0
        return gone, self.hit - sum(self.rows[i][1] for i in gone), self.miss - sum(self.rows[i][2] for i in gone)


def _p_miss(order: list[tuple[_DrawPool, ...]], taken: frozenset[str] = frozenset()) -> float:
    """P(no hit) when each draw uses the first of its pools that still has mods."""
    if not order:
        return 1.0
    for pool in order[0]:
        gone, hit, miss = pool.left(taken)
        if len(gone) < len(pool.rows):
            break
    else:
        return 1.0  # nothing left to offer
    if len(order) == 1:
        return miss / (hit + miss)
    return sum(
        w / (hit + miss) * _p_miss(order[1:], taken | groups)
        for i, (groups, _, w) in enumerate(pool.rows)
        if w > 0 and i not in gone
    )


def _p_hit(p_miss: float, echoes: int) -> float:
    """P(hit) with `echoes` full rerolls. Float dust from a certain miss counts as zero."""
    one = max(0.0, min(1.0, 1.0 - p_miss))
    p = 1.0 - (1.0 - one) ** (1 + echoes) if one >= 1e-12 else 0.0
    return p if p >= 1e-12 else 0.0


def exact_desecrate_hit_prob(entries: list[Entry], is_hit: Callable[[Entry], bool], k: int = 3, echoes: int = 0) -> float:
    """Exact P(at least one hit) in `k` weighted draws from one pool, each removing the drawn mod's groups.

    `echoes` adds full rerolls. This is the plain draw; `Well` knows how the game mixes the two kinds of mod.
    """
    pool = _DrawPool(entries, is_hit)
    return _p_hit(_p_miss([(pool,)] * k), echoes) if pool.hit > 0 else 0.0


def draw_offer(entries: list[Entry], k: int = 3, rng: Any = None, taken: frozenset[str] = frozenset()) -> list[Entry]:
    """Randomly draw up to `k` mods by weight; no two share a mod group with each other or with `taken`."""
    r = rng if rng is not None else random
    offer: list[Entry] = []
    pool = [e for e in entries if e["weight"] > 0 and mod_groups(e).isdisjoint(taken)]
    while len(offer) < k and pool:
        chosen = r.choices(pool, [e["weight"] for e in pool])[0]
        offer.append(chosen)
        pool = [e for e in pool if mod_groups(e).isdisjoint(mod_groups(chosen))]
    return offer


class Well:
    """The Well of Souls for one item, side and optional Lord ("ulaman", "amanamu", "kurgal")."""

    def __init__(
        self,
        item: Item,
        side: str,
        lord: str | None = None,
        min_ilvl: int = 0,
        family_exemption: bool = True,
        blocked_families: set[str] | None = None,
    ):
        entries = item.desecrated_candidates(
            side, poolname=lord, include_normal=True, min_ilvl=min_ilvl,
            family_exemption=family_exemption, blocked_families=blocked_families,
        )
        self.lord = lord
        self.exclusive = [e for e in entries if e["is_lich"]]
        self.ordinary = [e for e in entries if not e["is_lich"]]

    def __bool__(self) -> bool:
        return bool(self.exclusive or self.ordinary)

    def _splits(self) -> list[tuple[int, float]]:
        """`(how many choices are Desecrated-only, chance)`."""
        if not self.exclusive:
            return [(0, 1.0)]
        if self.lord:
            return [(CHOICES, 1.0)]
        p = EXTRA_EXCLUSIVE_CHANCE
        return [(1, (1 - p) ** 2), (2, 2 * p * (1 - p)), (3, p * p)]

    def hit_prob(self, is_hit: Callable[[Entry], bool], echoes: int = 0) -> float:
        """Exact P(at least one of the 3 choices is a hit), with `echoes` full rerolls (Omen of Abyssal Echoes)."""
        exclusive, ordinary = _DrawPool(self.exclusive, is_hit), _DrawPool(self.ordinary, is_hit)
        if exclusive.hit + ordinary.hit <= 0:
            return 0.0
        miss = sum(
            p * _p_miss([(exclusive, ordinary)] * n + [(ordinary, exclusive)] * (CHOICES - n))
            for n, p in self._splits()
        )
        return _p_hit(miss, echoes)

    def draw(self, rng: Any = None) -> list[Entry]:
        """One random offer."""
        r = rng if rng is not None else random
        splits = self._splits()
        n = splits[0][0] if len(splits) == 1 else r.choices([n for n, _ in splits], [p for _, p in splits])[0]
        offer: list[Entry] = []
        for entries, upto in ((self.exclusive, n), (self.ordinary, CHOICES), (self.exclusive, CHOICES)):
            taken = frozenset().union(*(mod_groups(e) for e in offer))
            offer += draw_offer(entries, upto - len(offer), rng, taken)
        return offer

    def estimates(self) -> set[str]:
        """Which estimates the odds of this offer depend on."""
        if not self.exclusive:
            return set()
        if not self.lord:
            return {"well_split", "hidden_weights"}
        groups = {mod_groups(e) for e in self.exclusive}
        out = {"lord_fill"} if len(groups) < CHOICES else set()
        # With 3 choices for at most 3 mods, all are shown and their weights do not matter.
        if len(self.exclusive) > min(len(groups), CHOICES):
            out.add("hidden_weights")
        return out
