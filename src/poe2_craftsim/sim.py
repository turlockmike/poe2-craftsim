"""Profit-craft Monte Carlo batch funnel simulator & sensitivity analysis."""
from __future__ import annotations

import os
import random
import statistics
from collections import Counter
from typing import Any

from .estimates import divine_price, explain
from .model import Pool, Valuer, effective_bailout_value, load_json
from .ops import Crafter


def pct(xs: list[float], p: float) -> float:
    if not xs:
        return 0.0
    s = sorted(xs)
    k = (len(s) - 1) * p / 100.0
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def fmt(ex: float, div: float) -> str:
    return f"{ex / div:.2f} div" if abs(ex) >= div / 2 else f"{ex:.0f} ex"


def resolve_path(path: str, base_dirs: list[str]) -> str:
    if os.path.isabs(path) or os.path.exists(path):
        return path
    for d in base_dirs:
        cand = os.path.join(d, path)
        if os.path.exists(cand):
            return cand
    return path


def load_prices(
    root_dir: str,
    recipe: dict[str, Any],
    prices_override_path: str | None = None,
) -> dict[str, float]:
    prices: dict[str, float] = {}
    search_dirs = [os.getcwd(), root_dir]
    for default_rel in ("data/prices_day3.json", "data/prices_midleague.json"):
        dp = resolve_path(default_rel, search_dirs)
        if os.path.exists(dp):
            prices.update({k: float(v) for k, v in load_json(dp).items() if not k.startswith("_") and isinstance(v, (int, float))})
            break
    if "prices_file" in recipe:
        pf = resolve_path(recipe["prices_file"], search_dirs)
        if os.path.exists(pf):
            prices.update({k: float(v) for k, v in load_json(pf).items() if not k.startswith("_") and isinstance(v, (int, float))})
    if prices_override_path:
        ov = resolve_path(prices_override_path, search_dirs)
        prices.update({k: float(v) for k, v in load_json(ov).items() if not k.startswith("_") and isinstance(v, (int, float))})
    prices.update({k: float(v) for k, v in recipe.get("prices", {}).items() if not k.startswith("_") and isinstance(v, (int, float))})
    return prices


def simulate(
    recipe_path: str,
    root_dir: str,
    n: int = 20000,
    batch: int = 20,
    seed: int | None = None,
    quiet: bool = False,
    pscale: float = 1.0,
    prices_override_path: str | None = None,
    price_overrides: dict[str, float] | None = None,
    recycle_3_to_1: bool | None = None,
    bailout_value: float | None = None,
    partial_hit_resale: float | None = None,
    corrupted: bool | None = None,
) -> dict[str, Any]:
    search_dirs = [os.getcwd(), root_dir, os.path.dirname(os.path.abspath(recipe_path))]
    recipe = load_json(resolve_path(recipe_path, search_dirs))
    pool = Pool(load_json(resolve_path(recipe.get("pool", "data/ring_pool.json"), search_dirs)))
    valuer = Valuer(load_json(resolve_path(recipe.get("values", "data/values_attack_ring_day3.json"), search_dirs)))
    prices = load_prices(root_dir, recipe, prices_override_path)
    if price_overrides:
        prices.update(price_overrides)
    div = divine_price(prices)
    rng = random.Random(seed) if seed is not None else random.Random()

    use_recycle = bool(recipe.get("recycle_3_to_1", False)) if recycle_3_to_1 is None else bool(recycle_3_to_1)
    is_corrupted = bool(recipe.get("corrupted", False)) if corrupted is None else bool(corrupted)
    base_bailout = float(recipe.get("bailout_value", 0.0)) if bailout_value is None else float(bailout_value)
    phr = float(recipe.get("partial_hit_resale", 0.0)) if partial_hit_resale is None else float(partial_hit_resale)
    base_cost = float(recipe.get("start", {}).get("cost", 0.0))
    has_recovery = use_recycle or base_bailout > 0.0 or phr > 0.0
    # Validate recovery parameters eagerly even when n == 0.
    base_recovery = effective_bailout_value(
        base_cost,
        bailout_value=base_bailout,
        recycle_3_to_1=use_recycle,
        corrupted=is_corrupted,
        partial_hit_resale=phr,
    )

    cr = Crafter(recipe, pool, valuer, prices, rng=rng)
    rows: list[tuple[float, float, float, str, str, str]] = []
    recovered_floor_cnt = 0
    recovered_patient_cnt = 0
    for _ in range(n):
        it = cr.craft()
        fl, pa, rule = valuer.value(it)
        pa_s = pa * pscale
        if has_recovery:
            it_corrupted = is_corrupted or bool(it.corrupted)
            rec = effective_bailout_value(
                base_cost,
                bailout_value=base_bailout,
                recycle_3_to_1=use_recycle,
                corrupted=it_corrupted,
                partial_hit_resale=phr,
            )
            if rec > fl:
                fl = rec
                recovered_floor_cnt += 1
            if rec > pa_s:
                pa_s = rec
                recovered_patient_cnt += 1
        rows.append((it.cost, fl, pa_s, rule, it.stage_reached, it.exit_reason))

    costs = [r[0] for r in rows]
    floors = [r[1] for r in rows]
    pats = [r[2] for r in rows]
    prof_f = [f - c for c, f, p, *_ in rows]
    prof_p = [p - c for c, f, p, *_ in rows]

    exits = Counter(r[5] for r in rows)
    exit_cost: dict[str, list[float]] = {}
    exit_rev_f: dict[str, list[float]] = {}
    exit_rev_p: dict[str, list[float]] = {}
    for c, fl, pa, _rule, _stage, ex_reason in rows:
        exit_cost.setdefault(ex_reason, []).append(c)
        exit_rev_f.setdefault(ex_reason, []).append(fl)
        exit_rev_p.setdefault(ex_reason, []).append(pa)

    tot_rev_f = sum(floors) or 1.0
    tot_rev_p = sum(pats) or 1.0
    funnel = []
    for ex_reason, cnt in exits.most_common():
        funnel.append({
            "exit": ex_reason,
            "rate": cnt / n,
            "avg_cost": statistics.mean(exit_cost[ex_reason]),
            "avg_floor": statistics.mean(exit_rev_f[ex_reason]),
            "avg_patient": statistics.mean(exit_rev_p[ex_reason]),
            "rev_share_floor": sum(exit_rev_f[ex_reason]) / tot_rev_f,
            "rev_share_patient": sum(exit_rev_p[ex_reason]) / tot_rev_p,
        })

    rule_counts = Counter(r[3] for r in rows)
    rule_meta: dict[str, tuple[float, float, float, float]] = {}
    for rule in rule_counts:
        r_fl = [r[1] for r in rows if r[3] == rule]
        r_pa = [r[2] for r in rows if r[3] == rule]
        rule_meta[rule] = (
            statistics.mean(r_fl),
            statistics.mean(r_pa),
            sum(r_fl) / tot_rev_f,
            sum(r_pa) / tot_rev_p,
        )

    mean_cost = statistics.mean(costs)
    res: dict[str, Any] = dict(
        name=recipe.get("name", os.path.basename(recipe_path)),
        n=n,
        cost=mean_cost,
        cost_p90=pct(costs, 90),
        floor=statistics.mean(floors),
        patient=statistics.mean(pats),
        ev_floor=statistics.mean(prof_f),
        ev_patient=statistics.mean(prof_p),
        roi_floor=(statistics.mean(prof_f) / mean_cost) if mean_cost > 0 else 0.0,
        roi_patient=(statistics.mean(prof_p) / mean_cost) if mean_cost > 0 else 0.0,
        p_profit_floor=sum(x > 0 for x in prof_f) / n,
        p_profit_patient=sum(x > 0 for x in prof_p) / n,
        rules=rule_counts,
        rule_meta=rule_meta,
        funnel=funnel,
        div=div,
        recycle_3_to_1=use_recycle,
        bailout_value=base_bailout,
        partial_hit_resale=phr,
        corrupted=is_corrupted,
        effective_bailout_ex=base_recovery,
        recovery_rate_floor=(recovered_floor_cnt / n) if n > 0 else 0.0,
        recovery_rate_patient=(recovered_patient_cnt / n) if n > 0 else 0.0,
        estimates=sorted(cr.estimates),
        missing_prices=sorted(cr.price_list.missing),
    )

    if batch > 1:
        bf, bp, bcost = [], [], []
        for _ in range(2500):
            idx = [rng.randrange(n) for _ in range(batch)]
            bf.append(sum(prof_f[i] for i in idx))
            bp.append(sum(prof_p[i] for i in idx))
            bcost.append(sum(costs[i] for i in idx))
        res["batch"] = dict(
            size=batch,
            bankroll_med=pct(bcost, 50),
            bankroll_p90=pct(bcost, 90),
            floor=(pct(bf, 5), pct(bf, 50), pct(bf, 95), sum(x > 0 for x in bf) / 2500),
            patient=(pct(bp, 5), pct(bp, 50), pct(bp, 95), sum(x > 0 for x in bp) / 2500),
        )

    if not quiet:
        print_result(res)
    return res


def print_result(res: dict[str, Any]) -> None:
    div = res["div"]
    print(f"== {res['name']}  (n={res['n']}, 1 div = {div:.0f} ex)")
    if res.get("recycle_3_to_1") or res.get("bailout_value", 0.0) > 0.0 or res.get("partial_hit_resale", 0.0) > 0.0:
        parts = []
        if res.get("recycle_3_to_1"):
            parts.append("3-to-1 reforge" + (" (blocked: corrupted)" if res.get("corrupted") else ""))
        if res.get("bailout_value", 0.0) > 0.0:
            parts.append(f"bailout {fmt(res['bailout_value'], div)}")
        if res.get("partial_hit_resale", 0.0) > 0.0:
            parts.append(f"partial resale {fmt(res['partial_hit_resale'], div)}")
        print(
            f"  recovery        {', '.join(parts)}"
            f"  (floor {fmt(res.get('effective_bailout_ex', 0.0), div)},"
            f" triggered {res.get('recovery_rate_floor', 0.0):.1%} fl / {res.get('recovery_rate_patient', 0.0):.1%} pat)"
        )
    print(f"  cost/ring       {fmt(res['cost'], div):>12}   (p90 single cost {fmt(res['cost_p90'], div)})")
    print(f"  sale floor      {fmt(res['floor'], div):>12}   EV {fmt(res['ev_floor'], div):>10}  ({res['roi_floor']:+.0%} ROI)  P(profit) {res['p_profit_floor']:.0%}")
    print(f"  sale patient    {fmt(res['patient'], div):>12}   EV {fmt(res['ev_patient'], div):>10}  ({res['roi_patient']:+.0%} ROI)  P(profit) {res['p_profit_patient']:.0%}")
    if "batch" in res:
        b = res["batch"]
        print(f"  batch of {b['size']:>3} cash outlay      median {fmt(b['bankroll_med'], div):>10}  p90 bankroll needed {fmt(b['bankroll_p90'], div):>10}")
        for k in ("floor", "patient"):
            p5, p50, p95, pp = b[k]
            print(f"  batch of {b['size']:>3} {k:<8} profit p5 {fmt(p5, div):>10}  median {fmt(p50, div):>10}  p95 {fmt(p95, div):>10}  P(batch>0) {pp:.0%}")

    if len(res["funnel"]) > 1:
        print("  funnel exits:")
        for st in res["funnel"]:
            print(
                f"    {st['rate']:6.1%}  {st['exit']:<24} avg cost {fmt(st['avg_cost'], div):>9}"
                f"  floor {fmt(st['avg_floor'], div):>9} ({st['rev_share_floor']:4.0%} rev)"
                f"  patient {fmt(st['avg_patient'], div):>9} ({st['rev_share_patient']:4.0%} rev)"
            )

    print("  outcomes:")
    tot = res["n"]
    for rule, c in res["rules"].most_common(15):
        fl, pa, rf, rp = res["rule_meta"][rule]
        print(
            f"    {c / tot:6.1%}  {rule:<62} floor {fmt(fl, div):>9} ({rf:3.0%})  patient {fmt(pa, div):>9} ({rp:3.0%})"
        )
    for line in explain(res["estimates"], res["missing_prices"]):
        print(line)


def run_sensitivity(
    recipe_path: str,
    root_dir: str,
    currency: str,
    multipliers: list[float],
    n: int = 12000,
    batch: int = 20,
    seed: int = 42,
    prices_override_path: str | None = None,
    recycle_3_to_1: bool | None = None,
    bailout_value: float | None = None,
    partial_hit_resale: float | None = None,
) -> list[dict[str, Any]]:
    search_dirs = [os.getcwd(), root_dir]
    recipe = load_json(resolve_path(recipe_path, search_dirs))
    base_prices = load_prices(root_dir, recipe, prices_override_path)
    if currency not in base_prices:
        raise SystemExit(f"currency {currency!r} not found in price table")
    base_p = base_prices[currency]
    out = []
    for mult in multipliers:
        val = base_p * mult
        res = simulate(
            recipe_path, root_dir, n=n, batch=batch, seed=seed, quiet=True,
            prices_override_path=prices_override_path, price_overrides={currency: val},
            recycle_3_to_1=recycle_3_to_1, bailout_value=bailout_value,
            partial_hit_resale=partial_hit_resale,
        )
        res["sweep_mult"] = mult
        res["sweep_price"] = val
        out.append(res)
    return out
