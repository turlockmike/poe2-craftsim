"""Ranks the possible next crafting actions on an item by exact odds and cost."""
from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

from .estimates import PriceList
from .model import (
    CATALYST_TAG_MAP,
    CURRENCY_MIN_ILVL,
    GNAWED_BONE_MAX_ILVL,
    Item,
)
from .odds import (
    _ABYSSAL_LORD_OMENS,
    _catalyst_fill_cost,
    _slot_craft_rules,
    confidence_tries,
    exact_add_distribution,
    exact_double_exalt_hit_prob,
)
from .well import Well

EXALTS = (("normal", "Exalted Orb"), ("greater", "Greater Exalted Orb"), ("perfect", "Perfect Exalted Orb"))
SIDE_WORDS = {"prefix": "Sinistral", "suffix": "Dextral"}
ECHOES = "Omen of Abyssal Echoes"


def compare_next_actions(
    item: Item,
    target_families: list[str],
    max_tier: int,
    prices: dict[str, float],
    side: str | None = None,
    blocked_families: set[str] | list[str] | None = None,
    side_split: bool = False,
    include_greater_exalt_omen: bool = True,
    allow_catalysts: bool | None = None,
) -> list[dict[str, Any]]:
    """Exact comparison of every candidate next orb/omen/catalyst on `item`, cheapest expected cost first.

    Includes closed-form 63% / 80% / 90% confidence-interval tries & costs, optional
    mod-blocking gain comparison (`blocked_families`), optional 50/50 `side_split`,
    and exact 2-mod without-replacement `Omen of Greater Exaltation` math.

    Each row's `estimates` names the entries of `estimates.ESTIMATES` its odds or cost depend on,
    and `missing_prices` the currencies that had no price.
    """
    if item.corrupted or item.rarity != "rare":
        return []
    ranking = _Ranking(item, target_families, max_tier, prices, side, blocked_families, side_split)
    can_catalyse = _slot_craft_rules(item.base)[0] if allow_catalysts is None else bool(allow_catalysts)
    rows = [*ranking.exalts(can_catalyse, include_greater_exalt_omen), *ranking.bones()]
    rows.sort(key=lambda r: r["ev_cost_to_hit_ex"])
    return rows


class _Ranking:
    """The question (item, targets, prices) shared by every row."""

    def __init__(
        self,
        item: Item,
        target_families: list[str],
        max_tier: int,
        prices: dict[str, float],
        side: str | None,
        blocked_families: set[str] | list[str] | None,
        side_split: bool,
    ):
        self.item = item
        self.targets = set(target_families)
        self.max_tier = max_tier
        self.prices = prices
        self.side = side
        self.blocked = {f.strip() for f in (blocked_families or ()) if f and f.strip()} or None
        self.side_split = side_split
        self.both_open = item.open_side("prefix") and item.open_side("suffix")

    def is_hit(self, d: dict[str, Any]) -> bool:
        return d["family"] in self.targets and (self.max_tier <= 0 or d["tier"] <= 0 or d["tier"] <= self.max_tier)

    def row(
        self,
        action: str,
        odds: Callable[[set[str] | None], float],
        currencies: list[str | tuple[str, ...]],
        estimates: set[str],
        catalyst: str | None = None,
        top_hits: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any] | None:
        """One table row, or None when the action cannot hit. `odds` takes the blocked families."""
        prob = odds(self.blocked)
        if prob <= 0:
            return None
        price = PriceList(self.prices)
        cost = sum(price(*((c,) if isinstance(c, str) else c)) for c in currencies)
        if catalyst:
            cost += _catalyst_fill_cost(self.item, catalyst, price)
        row: dict[str, Any] = {
            "action": action,
            "prob": prob,
            "cost_ex": cost,
            "ev_cost_to_hit_ex": cost / prob,
            "top_hits": top_hits or [],
            "estimates": sorted(estimates | ({"fallback_price"} if price.missing else set())),
            "missing_prices": sorted(price.missing),
            **confidence_tries(prob, cost),
        }
        if self.blocked is not None:
            plain = odds(None)
            row["unblocked_prob"] = plain
            row["gain_pct"] = (prob - plain) / plain * 100.0 if plain > 0 else 0.0
        return row

    # --- Exalts ---
    def exalts(self, can_catalyse: bool, with_greater_omen: bool) -> Iterator[dict[str, Any]]:
        """Exalt variants (normal, greater, perfect) x side omen x catalyst x Omen of Greater Exaltation."""
        sides = [self.side] if self.side or not self.both_open else [None, "prefix", "suffix"]
        tags = set().union(*(self.item.pool.family_tags(fam) for fam in self.targets)) if can_catalyse else set()
        catalysts = [(name, tag) for name, tag in CATALYST_TAG_MAP.items() if tag in tags]
        for grade, orb in EXALTS:
            for side in sides:
                if not any(self.item.open_side(s) for s in ((side,) if side else ("prefix", "suffix"))):
                    continue
                currencies: list[str | tuple[str, ...]] = [orb]
                label = orb
                if side and self.both_open:
                    currencies.append(f"Omen of {SIDE_WORDS[side]} Exaltation")
                    label += f" + {SIDE_WORDS[side]}"
                plain = yield from self._exalt_rows(label, currencies, side, grade, None, with_greater_omen, 0.0)
                for name, tag in catalysts:
                    yield from self._exalt_rows(
                        f"{name} ({self.item.max_quality}%) + Catalysing + {label}",
                        [*currencies, "Omen of Catalysing Exaltation"],
                        side, grade, (name, tag), with_greater_omen, plain,
                    )

    def _exalt_rows(
        self,
        label: str,
        currencies: list[str | tuple[str, ...]],
        side: str | None,
        grade: str,
        catalyst: tuple[str, str] | None,
        with_greater_omen: bool,
        beat: float,
    ) -> Iterator[dict[str, Any]]:
        """The one-mod and two-mod rows of one Exalt; returns the one-mod odds. Rows no better than `beat` are left out."""
        item = self.item
        name, tag = catalyst or (None, None)
        options: dict[str, Any] = {
            "side": side, "grade": grade, "side_split": self.side_split,
            "bias_tag": tag, "quality": float(item.max_quality) if tag else 0.0,
        }

        def one(blocked: set[str] | None) -> float:
            return sum(d["prob"] for d in exact_add_distribution(item, blocked_families=blocked, **options) if self.is_hit(d))

        def two(blocked: set[str] | None) -> float:
            return exact_double_exalt_hit_prob(item, self.is_hit, blocked_families=blocked, **options)

        estimates = item.estimates()
        if side is None and self.both_open:
            estimates.add("side_split" if self.side_split else "side_by_weight")
        if tag:
            estimates |= {"catalyst_weight", "catalyst_gain"}
        prob = one(self.blocked)
        if prob <= beat + (1e-6 if tag else 0.0):
            return prob
        hits = [d for d in exact_add_distribution(item, blocked_families=self.blocked, **options) if self.is_hit(d)]
        row = self.row(label, one, currencies, estimates, name, sorted(hits, key=lambda d: -d["prob"])[:4])
        if row:
            yield row
        free = item.open_slots(side) if side else item.open_slots("prefix") + item.open_slots("suffix")
        if with_greater_omen and free >= 2 and two(self.blocked) > prob + 1e-9:
            row = self.row(f"{label} + Greater Exalt Omen", two, [*currencies, "Omen of Greater Exaltation"], estimates, name)
            if row:
                yield row
        return prob

    # --- Desecration ---
    def bones(self) -> Iterator[dict[str, Any]]:
        """Bones on every eligible side (open, or full with >=1 unfractured/revealed mod via
        Sinistral/Dextral Necromancy), with and without Abyssal Echoes, a higher floor or a Lord omen."""
        if self.item.has_desecrated():
            return
        _, preserved, ancient, allow_lord_omens = _slot_craft_rules(self.item.base)
        bones = [(preserved, 0)]
        gnawed = preserved.replace("Preserved ", "Gnawed ")
        if self.item.ilvl <= GNAWED_BONE_MAX_ILVL and gnawed in self.prices:
            bones.insert(0, (gnawed, 0))
        if self.item.ilvl >= CURRENCY_MIN_ILVL["ancient_bone"]:
            bones.append((ancient, CURRENCY_MIN_ILVL["ancient_bone"]))

        for side in [self.side] if self.side else ["prefix", "suffix"]:
            is_open = self.item.open_side(side)
            if is_open:
                branch_items = [self.item]
            else:
                removable = [
                    idx for idx, m in enumerate(self.item.mods)
                    if m.side == side and not m.fractured and not m.unrevealed
                ]
                if not removable:
                    continue
                branch_items = []
                for idx in removable:
                    sub = self.item.clone()
                    del sub.mods[idx]
                    branch_items.append(sub)
            omens: list[str | tuple[str, ...]] = []
            label = f"({side})"
            if self.both_open or not is_open:
                omens.append(f"Omen of {SIDE_WORDS[side]} Necromancy")
                label += f" + {SIDE_WORDS[side]} Necro"
            for bone, floor in bones:
                yield from self._bone_rows(f"{bone} {label}", [bone, *omens], branch_items, side, None, floor)
            if allow_lord_omens:
                kind = preserved.split()[-1]
                for lord, names in _ABYSSAL_LORD_OMENS:
                    # Only worth it for that Lord's own mods: it never raises the odds of an ordinary one.
                    if any(
                        self.is_hit(e)
                        for sub in branch_items
                        for e in Well(sub, side, lord, blocked_families=self.blocked).exclusive
                    ):
                        yield from self._bone_rows(
                            f"{kind} + {lord.title()} Omen {label}",
                            [preserved, *omens, names],
                            branch_items,
                            side,
                            lord,
                            0,
                        )

    def _bone_rows(
        self,
        label: str,
        currencies: list[str | tuple[str, ...]],
        branch_items: list[Item],
        side: str,
        lord: str | None,
        floor: int,
    ) -> Iterator[dict[str, Any]]:
        wells = [Well(sub, side, lord, floor, blocked_families=self.blocked) for sub in branch_items]
        unblocked = [Well(sub, side, lord, floor) for sub in branch_items] if self.blocked else wells
        estimates: set[str] = set()
        for sub, w in zip(branch_items, wells, strict=True):
            estimates |= w.estimates() | sub.estimates(well=True)
        n = len(branch_items)
        for echoes in (0, 1):
            # Abyssal Echoes is spent on the reveal even when no reroll is needed.
            row = self.row(
                label + (" + Echoes" if echoes else ""),
                lambda blocked, echoes=echoes: sum(
                    w.hit_prob(self.is_hit, echoes) for w in (wells if blocked else unblocked)
                ) / n,
                [*currencies, ECHOES] if echoes else currencies,
                estimates,
            )
            if row:
                yield row
