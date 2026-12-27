"""Command-line interface for poe2-craftsim."""
from __future__ import annotations

import argparse
import glob
import json
import os
import random
import sys
from collections import Counter
from typing import Any

from .coe2 import Coe2Database, fetch_coe2_data, load_coe2_file
from .estimates import FALLBACK_PRICES, divine_price, explain
from .exact import (
    compare_next_actions,
    compute_block_summary,
    confidence_tries,
    find_ilvl_sweetspot,
    solve_mdp,
)
from .markov import analyze_funnel_stops, evaluate_markov_recipe
from .model import Item, Pool, Valuer, load_json, parse_item_text
from .ops import Crafter
from .prices import fetch_ninja_prices
from .sim import fmt, load_prices, resolve_path, run_sensitivity, simulate

# Repo root when run from editable checkout; falls back to cwd
PKG_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _ensure_utf8() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _read_item(text: str, pool: Pool, args: argparse.Namespace) -> Item:
    item = parse_item_text(text, pool, default_base=args.base, default_ilvl=args.ilvl)
    for line in item.unread:
        print(f"  WARNING: not a mod of this pool, so it is ignored: {line}")
    return item


def _print_estimates(*results: dict[str, Any]) -> None:
    """Explain every estimate behind the printed numbers, once each."""
    keys = {k for r in results for k in r.get("estimates", ())}
    for line in explain(keys, {m for r in results for m in r.get("missing_prices", ())}):
        print(line)


def _basis(row: dict[str, Any]) -> str:
    return "estimate" if row["estimates"] else "mod data"


def cmd_run(args: argparse.Namespace) -> None:
    simulate(
        args.recipe, PKG_ROOT, n=args.n, batch=args.batch, seed=args.seed,
        pscale=args.patient_scale, prices_override_path=args.prices,
        recycle_3_to_1=args.recycle_3_to_1, bailout_value=args.bailout_value,
    )


def cmd_compare(args: argparse.Namespace) -> None:
    paths = [p for g in args.recipes for p in sorted(glob.glob(g))]
    if not paths:
        raise SystemExit("no recipes matched")
    out = []
    for p in paths:
        out.append(simulate(
            p, PKG_ROOT, n=args.n, batch=args.batch, seed=args.seed, quiet=True,
            pscale=args.patient_scale, prices_override_path=args.prices,
            recycle_3_to_1=args.recycle_3_to_1, bailout_value=args.bailout_value,
        ))
    div = out[0]["div"]
    sort_key = "ev_floor" if args.sort == "floor" else "ev_patient"
    out.sort(key=lambda r: -r[sort_key])
    print(
        f"{'recipe':<44} {'cost':>9} {'floor':>9} {'EV(floor)':>10} {'P>0':>5}"
        f" {'patient':>9} {'EV(pat)':>10} {'P>0':>5}  batch{args.batch} p5/med (floor | pat)"
    )
    for r in out:
        bf = r.get("batch", {}).get("floor", (0, 0, 0, 0))
        bp = r.get("batch", {}).get("patient", (0, 0, 0, 0))
        print(
            f"{r['name'][:44]:<44} {fmt(r['cost'], div):>9} {fmt(r['floor'], div):>9}"
            f" {fmt(r['ev_floor'], div):>10} {r['p_profit_floor']:>5.0%}"
            f" {fmt(r['patient'], div):>9} {fmt(r['ev_patient'], div):>10} {r['p_profit_patient']:>5.0%}"
            f"  {fmt(bf[0], div)}/{fmt(bf[1], div)} | {fmt(bp[0], div)}/{fmt(bp[1], div)}"
        )
    _print_estimates(*out)
    if args.json:
        cleaned = []
        for r in out:
            item = {}
            for k, v in r.items():
                if isinstance(v, Counter):
                    item[k] = dict(v)
                elif k != "rule_meta":
                    item[k] = v
            cleaned.append(item)
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(cleaned, f, indent=1)


def cmd_trace(args: argparse.Namespace) -> None:
    dirs = [os.getcwd(), PKG_ROOT]
    recipe = load_json(resolve_path(args.recipe, dirs))
    pool = Pool(load_json(resolve_path(recipe.get("pool", "data/ring_pool.json"), dirs)))
    valuer = Valuer(load_json(resolve_path(recipe.get("values", "data/values_attack_ring_day3.json"), dirs)))
    prices = load_prices(PKG_ROOT, recipe, args.prices)
    rng = random.Random(args.seed) if args.seed is not None else random.Random()
    cr = Crafter(recipe, pool, valuer, prices, rng=rng)
    div = divine_price(prices)
    for i in range(args.n):
        it = cr.craft()
        print(f"--- Item #{i + 1} (exit: {it.exit_reason}) ---")
        print(it)
        print("  steps:", ", ".join(f"{op}{'' if ok is True else '(' + str(ok) + ')'}" for op, ok in it.log))
        fl, pa, rule = valuer.value(it)
        print(f"  -> {rule}: floor {fmt(fl, div)} (net {fmt(fl - it.cost, div)}), patient {fmt(pa, div)} (net {fmt(pa - it.cost, div)})\n")
    _print_estimates({"estimates": cr.estimates, "missing_prices": cr.price_list.missing})


def cmd_odds(args: argparse.Namespace) -> None:
    dirs = [os.getcwd(), PKG_ROOT]
    pool = Pool(load_json(resolve_path(args.pool, dirs)))
    prices = load_prices(PKG_ROOT, {}, args.prices)
    div = divine_price(prices)
    if args.file:
        with open(args.file, encoding="utf-8") as f:
            raw_text = f.read()
    else:
        raw_text = args.mods or ""
    it = _read_item(raw_text, pool, args)
    if args.rarity:
        it.rarity = args.rarity
    elif not raw_text.strip() and it.rarity == "normal":
        it.rarity = "rare"
    targets = [t.strip() for t in args.target.split(",") if t.strip()]
    blocked = [b.strip() for b in (args.block or "").split(",") if b.strip()]
    rows = compare_next_actions(
        it, targets, args.max_tier, prices,
        side=args.side,
        blocked_families=blocked or None,
        side_split=args.side_split,
    )
    split_lbl = ", 50/50 side-split" if args.side_split else ""
    print(f"== Exact Next-Step Odds ({it.base} i{it.ilvl}, {it.rarity}, {len(it.side('prefix'))}P/{len(it.side('suffix'))}S{split_lbl})")
    print(it)
    print(f"  Target families: {', '.join(targets)} (tier <= {args.max_tier if args.max_tier > 0 else 'any'})")
    if blocked:
        bs = compute_block_summary(
            it, targets, args.max_tier, blocked, side=args.side, side_split=args.side_split
        )
        print(
            f"  Mod block ({', '.join(bs['blocked_families'])}):"
            f" removed {bs['weight_removed']:.0f} weight"
            f" ({bs['unblocked_weight']:.0f} -> {bs['blocked_weight']:.0f}),"
            f" base Exalt {bs['unblocked_prob']:.2%} -> {bs['blocked_prob']:.2%}"
            f" ({bs['gain_pct']:+.1f}% gain)"
        )
    print()
    hdr = (
        f"{'action':<54} {'P(hit)':>7} {'1/P':>6} {'63/80/90%':>11}"
        f" {'step':>9} {'EV hit':>9} {'90% cost':>9}"
    )
    if blocked:
        hdr += f" {'blk%':>7}"
    print(hdr + "  basis")
    for r in rows[:args.top]:
        p = r["prob"]
        ci_str = f"{r['tries_63']}/{r['tries_80']}/{r['tries_90']}"
        line = (
            f"{r['action'][:54]:<54} {p:>6.2%} {1/p:>6.1f} {ci_str:>11}"
            f" {fmt(r['cost_ex'], div):>9} {fmt(r['ev_cost_to_hit_ex'], div):>9}"
            f" {fmt(r['cost_90_ex'], div):>9}"
        )
        if blocked:
            line += f" {r.get('gain_pct', 0.0):>+6.1f}%"
        print(f"{line}  {_basis(r)}")
    _print_estimates(*rows[:args.top])


def cmd_sweetspot(args: argparse.Namespace) -> None:
    dirs = [os.getcwd(), PKG_ROOT]
    pool = Pool(load_json(resolve_path(args.pool, dirs)))
    targets = [t.strip() for t in args.target.split(",") if t.strip()]
    blocked = [b.strip() for b in (args.block or "").split(",") if b.strip()]
    res = find_ilvl_sweetspot(
        pool,
        targets,
        base=args.base,
        max_tier=args.max_tier,
        side=args.side,
        grade=args.grade,
        min_ilvl=args.min_ilvl,
        max_ilvl=args.max_ilvl,
        side_split=args.side_split,
        blocked_families=blocked or None,
    )
    ci = confidence_tries(res["optimal_hit_prob"])
    side_lbl = res["side"] or "both"
    print(
        f"== Optimal ilvl Sweetspot ({res['base']}, side={side_lbl}, grade={res['grade']})"
    )
    print(
        f"  Target families: {', '.join(res['targets'])}"
        f" (tier <= {res['max_tier'] if res['max_tier'] > 0 else 'any'},"
        f" unlocks at ilvl {res['unlock_ilvl']})"
    )
    print(
        f"  Optimal ilvl:    {res['optimal_ilvl']}"
        f"   P(hit) {res['optimal_hit_prob']:.2%}"
        f"   1/P {res['optimal_expected_tries']:.1f}"
        f"   63/80/90% tries: {ci['tries_63']}/{ci['tries_80']}/{ci['tries_90']}"
        f"   (weight {res['optimal_target_weight']:.0f}/{res['optimal_total_weight']:.0f})"
    )
    g82 = f"{res['gain_vs_ilvl82_pct']:+.1f}%" if res["gain_vs_ilvl82_pct"] is not None else "n/a"
    g84 = f"{res['gain_vs_ilvl84_pct']:+.1f}%" if res["gain_vs_ilvl84_pct"] is not None else "n/a"
    print(
        f"  Benchmarks:      ilvl 82 = {res['ilvl82_hit_prob']:.2%} ({g82} gain)"
        f"  |  ilvl 84 = {res['ilvl84_hit_prob']:.2%} ({g84} gain)"
    )
    traps = res["dilution_traps"]
    if traps:
        print(f"\n  Dilution traps avoided above ilvl {res['optimal_ilvl']} (top {min(args.top, len(traps))}):")
        print(f"    {'family':<20} {'side':<7} {'unlock':>6} {'avoided wt':>11} {'tiers':>5}  text")
        for tr in traps[:args.top]:
            print(
                f"    {tr['family'][:20]:<20} {tr['side']:<7} {tr['unlock_ilvl']:>6}"
                f" {tr['avoided_weight']:>11.0f} {tr['tiers_avoided']:>5}  {tr['text']}"
            )
    else:
        print(f"\n  No dilution traps above ilvl {res['optimal_ilvl']} (up to ilvl {res['max_ilvl']}).")
    if res["breakpoints"]:
        print("\n  ilvl breakpoints:")
        print(f"    {'ilvl':>4} {'P(hit)':>8} {'1/P':>7} {'target/total wt':>16}  new dilution")
        for bp in res["breakpoints"]:
            wt_s = f"{bp['target_weight']:.0f}/{bp['total_weight']:.0f}"
            dil_s = (
                f"+{bp['newly_unlocked_dilution_weight']:.0f} ({', '.join(bp['newly_unlocked_families'][:4])})"
                if bp["newly_unlocked_dilution_weight"] > 0
                else "-"
            )
            tries_s = f"{bp['expected_tries']:.1f}" if bp["expected_tries"] is not None else "-"
            print(f"    {bp['ilvl']:>4} {bp['hit_prob']:>7.2%} {tries_s:>7} {wt_s:>16}  {dil_s}")
    _print_estimates(res)


def cmd_solve(args: argparse.Namespace) -> None:
    dirs = [os.getcwd(), PKG_ROOT]
    spec = load_json(resolve_path(args.spec, dirs))
    pool = Pool(load_json(resolve_path(spec.get("pool", "data/ring_pool.json"), dirs)))
    prices = load_prices(PKG_ROOT, spec, args.prices)
    res = solve_mdp(
        spec, pool, prices, mc_rollouts=args.rollouts, seed=args.seed,
        recycle_3_to_1=args.recycle_3_to_1, bailout_value=args.bailout_value,
    )
    div = res["div_ex"]
    print(f"== MDP Single-Craft Solver: {res['name']}  (1 div = {div:.0f} ex)")
    print(f"  Base: {res['base']} i{res['ilvl']} (base cost {fmt(res['base_cost_ex'], div)})")
    if res.get("recycle_3_to_1") or res.get("bailout_value_ex", 0.0) > 0.0:
        parts = []
        if res.get("recycle_3_to_1"):
            parts.append("3-to-1 Reforging Bench")
        if res.get("bailout_value_ex", 0.0) > 0.0:
            parts.append(f"bailout {fmt(res['bailout_value_ex'], div)}")
        print(
            f"  Recovery: {', '.join(parts)}"
            f" (effective restart cost {fmt(res['effective_restart_cost_ex'], div)})"
        )
    label = "Optimal expected cost V* (estimate):" if res["estimates"] or res["missing_prices"] else "Exact optimal expected cost V*:"
    print(f"  {label}  {fmt(res['expected_cost_ex'], div)}")
    print(
        f"  Rollout cost distribution (n={args.rollouts}):"
        f"  p10 {fmt(res['mc_p10_ex'], div)}  |  median {fmt(res['mc_p50_ex'], div)}"
        f"  |  p90 {fmt(res['mc_p90_ex'], div)}  |  p95 {fmt(res['mc_p95_ex'], div)}"
    )
    if res["buy_price_ex"] is not None:
        buy = float(res["buy_price_ex"])
        diff = buy - res["expected_cost_ex"]
        verdict = "CRAFT WINS" if diff > 0 else "BUY FROM TRADE"
        print(f"  Craft vs. Buy ({fmt(buy, div)}): {verdict} by {fmt(abs(diff), div)}")
    print("\n  Optimal policy (reachable states):")
    print(f"  {'state':<48} {'optimal move':<46} {'P(prog)':>8} {'rem V*':>10}  basis")
    for row in res["policy"][:args.max_states]:
        print(
            f"  {row['state'][:48]:<48} {row['action'][:46]:<46}"
            f" {row['p_progress']:>7.1%} {fmt(row['expected_remaining_ex'], div):>10}  {_basis(row)}"
        )
    _print_estimates(res)


def cmd_sensitivity(args: argparse.Namespace) -> None:
    mults = [float(x) for x in args.mults.split(",")]
    rows = run_sensitivity(
        args.recipe, PKG_ROOT, args.currency, mults, n=args.n, batch=args.batch,
        seed=args.seed, prices_override_path=args.prices,
        recycle_3_to_1=args.recycle_3_to_1, bailout_value=args.bailout_value,
    )
    div = rows[0]["div"]
    print(f"== Sensitivity: {rows[0]['name']} — sweeping {args.currency!r} (n={args.n}, batch={args.batch})")
    print(f"  {'mult':>6} {'price':>10} {'cost/ring':>10} {'EV(floor)':>10} {'EV(pat)':>10} {'batch p5(fl)':>13} {'batch med(fl)':>14} {'P(batch>0)':>11}")
    for r in rows:
        bf = r["batch"]["floor"]
        print(
            f"  {r['sweep_mult']:>5.2f}x {fmt(r['sweep_price'], div):>10} {fmt(r['cost'], div):>10}"
            f" {fmt(r['ev_floor'], div):>10} {fmt(r['ev_patient'], div):>10}"
            f" {fmt(bf[0], div):>13} {fmt(bf[1], div):>14} {bf[3]:>10.0%}"
        )
    _print_estimates(*rows)


def cmd_value(args: argparse.Namespace) -> None:
    dirs = [os.getcwd(), PKG_ROOT]
    pool = Pool(load_json(resolve_path(args.pool, dirs)))
    valuer = Valuer(load_json(resolve_path(args.values, dirs)))
    prices = load_prices(PKG_ROOT, {}, args.prices)
    div = divine_price(prices)
    it = _read_item(args.text, pool, args)
    fl, pa, rule = valuer.value(it)
    print(it)
    print(f"  Matched rule: {rule}")
    print(f"  Floor:   {fmt(fl, div)} ({fl:.0f} ex)")
    print(f"  Patient: {fmt(pa, div)} ({pa:.0f} ex)")


def cmd_fetch_prices(args: argparse.Namespace) -> None:
    data = fetch_ninja_prices(args.league)
    out_path = args.out
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    print(f"Wrote {len(data) - 2} live prices for {args.league!r} (1 div = {data['Divine Orb']} ex) -> {out_path}")


def cmd_fetch_coe2(args: argparse.Namespace) -> None:
    data = fetch_coe2_data(args.out)
    n_mods = len(data.get("modifiers", {}).get("seq", []))
    n_bases = len(data.get("bases", {}).get("seq", []))
    print(f"Fetched Craft of Exile 2 dataset ({n_mods} modifiers, {n_bases} base classes) -> {args.out}")


def cmd_ingest_slot(args: argparse.Namespace) -> None:
    dirs = [os.getcwd(), PKG_ROOT]
    coe_path = resolve_path(args.coe2, dirs)
    if not os.path.exists(coe_path):
        raise SystemExit(f"CoE2 dataset not found at {coe_path!r}. Run `poe2-craftsim fetch-coe2` first.")
    db = Coe2Database(load_coe2_file(coe_path))
    if args.list:
        for b in db.list_bases(args.slot):
            print(f"  {b['id_base']:>4}  {b['name']}")
        return
    if not args.slot:
        raise SystemExit("Provide a slot/base name (e.g. 'Solar Amulet', 'Ring', 'Attuned Wand') or --list")
    pool = db.export_slot_pool(args.slot, max_ilvl=args.ilvl)
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(pool, f, indent=1)
    print(
        f"Ingested {args.slot!r} (ilvl <= {args.ilvl}):"
        f" {len(pool['prefixes'])} prefix families, {len(pool['suffixes'])} suffix families,"
        f" {len(pool['bases'])} bases -> {args.out}"
    )


def cmd_markov(args: argparse.Namespace) -> None:
    dirs = [os.getcwd(), PKG_ROOT]
    recipe = load_json(resolve_path(args.chain, dirs))
    res = evaluate_markov_recipe(
        recipe, recycle_3_to_1=args.recycle_3_to_1, bailout_value=args.bailout_value,
    )
    div = float(recipe.get("div_ex", args.div_ex))
    print(f"== Exact Absorbing Markov Chain: {res['name']}  (1 div = {div:.0f} ex)")
    if res.get("recycle_3_to_1") or res.get("bailout_value", 0.0) > 0.0:
        parts = []
        if res.get("recycle_3_to_1"):
            parts.append("3-to-1 Reforging Bench")
        if res.get("bailout_value", 0.0) > 0.0:
            parts.append(f"bailout {fmt(res['bailout_value'], div)}")
        print(f"  Recovery:        {', '.join(parts)}")
    print(f"  Expected cost:   {fmt(res['expected_cost'], div)}")
    print(f"  Expected reward: {fmt(res['expected_reward'], div)}")
    print(f"  Expected EV:     {fmt(res['expected_value'], div)}")
    print("  Absorption probabilities:")
    for st, p in res["absorption_probabilities"].items():
        print(f"    {st:<24} {p:7.2%}")
    print("  Expected visits per transient state:")
    for st, v in res["expected_visits"].items():
        print(f"    {st:<24} {v:7.2f} visits   (continue EV {fmt(res['state_continue_ev'][st], div)})")
    if res["stop_counterfactuals"]:
        print("  Stop-and-sell counterfactuals:")
        print(f"    {'state':<18} {'continue EV':>12} {'stop sell':>12} {'local delta':>12} {'global delta':>13}  verdict")
        for c in res["stop_counterfactuals"]:
            print(
                f"    {c['state']:<18} {fmt(c['continue_ev'], div):>12} {fmt(c['stop_sell_value'], div):>12}"
                f" {fmt(c['local_delta'], div):>12} {fmt(c['global_delta'], div):>13}  {c['recommendation']}"
            )


def cmd_stops(args: argparse.Namespace) -> None:
    res = analyze_funnel_stops(
        args.recipe, PKG_ROOT, n=args.n, seed=args.seed, prices_override_path=args.prices,
        recycle_3_to_1=args.recycle_3_to_1, bailout_value=args.bailout_value,
    )
    div = res["div_ex"]
    print(f"== Funnel Gate Stop-Point Counterfactuals: {res['name']}  (n={res['n']}, 1 div = {div:.0f} ex)")
    if not res["gates"]:
        print("  (No named `gate` steps in this recipe.)")
        return
    print(
        f"  {'gate':<18} {'pass%':>6} {'rem cost':>9}"
        f" | {'stop(fl)':>9} {'cont(fl)':>9} {'verdict(fl)':<11}"
        f" | {'stop(pat)':>9} {'cont(pat)':>9} {'verdict(pat)':<11}"
    )
    for g in res["gates"]:
        print(
            f"  {g['gate']:<18} {g['pass_rate']:>5.1%} {fmt(g['avg_rem_cost'], div):>9}"
            f" | {fmt(g['stop_floor'], div):>9} {fmt(g['continue_floor'], div):>9} {g['verdict_floor']:<11}"
            f" | {fmt(g['stop_patient'], div):>9} {fmt(g['continue_patient'], div):>9} {g['verdict_patient']:<11}"
        )
    _print_estimates(res)


def main(argv: list[str] | None = None) -> None:
    _ensure_utf8()
    ap = argparse.ArgumentParser(
        prog="poe2-craftsim",
        description="Path of Exile 2 (1.0) exact single-craft MDP optimizer & profit-craft batch funnel simulator.",
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    def _add_recovery_flags(p: argparse.ArgumentParser) -> None:
        p.add_argument(
            "--recycle-3-to-1",
            action="store_true",
            default=None,
            help="Enable PoE 2 3-to-1 Reforging Bench recycling on uncorrupted bricked bases (amortizes restart base cost by 2/3)",
        )
        p.add_argument(
            "--bailout-value",
            type=float,
            default=None,
            help="Off-meta partial-hit resale bailout value (in ex) when abandoning/bricking a craft",
        )

    a = sub.add_parser("run", help="Run Monte Carlo profit-craft batch simulation")
    a.add_argument("recipe")
    a.add_argument("--n", type=int, default=20000)
    a.add_argument("--batch", type=int, default=20)
    a.add_argument("--seed", type=int)
    a.add_argument("--prices", help="Override prices JSON (e.g. data/prices_live.json)")
    a.add_argument("--patient-scale", type=float, default=1.0, help="Haircut multiplier on patient prices")
    _add_recovery_flags(a)
    a.set_defaults(fn=cmd_run)

    a = sub.add_parser("compare", help="Compare multiple profit-craft recipes side by side")
    a.add_argument("recipes", nargs="+")
    a.add_argument("--n", type=int, default=20000)
    a.add_argument("--batch", type=int, default=20)
    a.add_argument("--seed", type=int)
    a.add_argument("--prices", help="Override prices JSON")
    a.add_argument("--patient-scale", type=float, default=1.0)
    a.add_argument("--sort", choices=("patient", "floor"), default="patient")
    a.add_argument("--json", help="Save JSON summary to path")
    _add_recovery_flags(a)
    a.set_defaults(fn=cmd_compare)

    a = sub.add_parser("trace", help="Trace individual crafted items step by step")
    a.add_argument("recipe")
    a.add_argument("--n", type=int, default=3)
    a.add_argument("--seed", type=int)
    a.add_argument("--prices", help="Override prices JSON")
    a.set_defaults(fn=cmd_trace)

    a = sub.add_parser("odds", help="Single-craft exact next-step probability & EV comparison")
    a.add_argument("--mods", help="Item text (Ctrl+C paste or semicolon-separated mods)")
    a.add_argument("--file", help="Read item text from file")
    a.add_argument("--base", default="Gold Ring")
    a.add_argument("--ilvl", type=int, default=82)
    a.add_argument("--rarity", choices=("normal", "magic", "rare"))
    a.add_argument("--target", required=True, help="Comma-separated target families (e.g. all_res,ltng_res,cold_res)")
    a.add_argument("--max-tier", type=int, default=2)
    a.add_argument("--side", choices=("prefix", "suffix"))
    a.add_argument("--block", help="Comma-separated mod families to block (shows weight removed & gain %%)")
    a.add_argument("--side-split", action="store_true", help="Use 50/50 prefix-vs-suffix roll weighting when both sides are open")
    a.add_argument("--pool", default="data/ring_pool.json")
    a.add_argument("--prices", help="Override prices JSON")
    a.add_argument("--top", type=int, default=15)
    a.set_defaults(fn=cmd_odds)

    a = sub.add_parser("sweetspot", help="Find optimal item level minimizing mod-pool dilution traps")
    a.add_argument("--target", required=True, help="Comma-separated target families (e.g. all_res or fire_res,cold_res,ltng_res)")
    a.add_argument("--max-tier", type=int, default=1)
    a.add_argument("--side", choices=("prefix", "suffix"))
    a.add_argument("--grade", choices=("normal", "greater", "perfect"), default="normal")
    a.add_argument("--base", default=None, help="Base item name (defaults to first base in pool)")
    a.add_argument("--min-ilvl", type=int, default=1)
    a.add_argument("--max-ilvl", type=int, default=84)
    a.add_argument("--block", help="Comma-separated mod families assumed blocked")
    a.add_argument("--side-split", action="store_true", help="Use 50/50 prefix-vs-suffix weighting when evaluating both sides")
    a.add_argument("--pool", default="data/ring_pool.json")
    a.add_argument("--top", type=int, default=10, help="Max dilution traps to display")
    a.set_defaults(fn=cmd_sweetspot)

    a = sub.add_parser("solve", help="Single-craft exact MDP optimal-policy solver + cost percentiles")
    a.add_argument("spec", help="Single-craft target JSON spec (e.g. targets/attack_ring_day3.json)")
    a.add_argument("--prices", help="Override prices JSON")
    a.add_argument("--rollouts", type=int, default=10000)
    a.add_argument("--seed", type=int, default=42)
    a.add_argument("--max-states", type=int, default=25)
    _add_recovery_flags(a)
    a.set_defaults(fn=cmd_solve)

    a = sub.add_parser("sensitivity", help="Sweep a currency price to find profit-craft breakeven")
    a.add_argument("recipe")
    a.add_argument("--currency", required=True)
    a.add_argument("--mults", default="0.5,0.75,1.0,1.5,2.0,3.0")
    a.add_argument("--n", type=int, default=12000)
    a.add_argument("--batch", type=int, default=20)
    a.add_argument("--seed", type=int, default=42)
    a.add_argument("--prices", help="Override prices JSON")
    _add_recovery_flags(a)
    a.set_defaults(fn=cmd_sensitivity)

    a = sub.add_parser("value", help="Value a pasted or semicolon-separated item against valuation rules")
    a.add_argument("text")
    a.add_argument("--base", default="Gold Ring")
    a.add_argument("--ilvl", type=int, default=82)
    a.add_argument("--pool", default="data/ring_pool.json")
    a.add_argument("--values", default="data/values_attack_ring_day3.json")
    a.add_argument("--prices", help="Override prices JSON")
    a.set_defaults(fn=cmd_value)

    a = sub.add_parser("fetch-prices", help="Fetch live PoE 2 exchange prices from poe.ninja")
    a.add_argument("--league", default="Conquerors of Wraeclast", help="Active PoE 2 league name on poe.ninja")
    a.add_argument("--out", default="data/prices_live.json", help="Output JSON path")
    a.set_defaults(fn=cmd_fetch_prices)

    a = sub.add_parser("fetch-coe2", help="Download Craft of Exile 2 upstream poec_data.json")
    a.add_argument("--out", default="data/coe2_data.json", help="Output JSON path")
    a.set_defaults(fn=cmd_fetch_coe2)

    a = sub.add_parser("ingest-slot", help="Slice any PoE 2 item slot from CoE2 data into a *_pool.json")
    a.add_argument("slot", nargs="?", help="Base class or item name (e.g. 'Solar Amulet', 'Attuned Wand', 'Ring')")
    a.add_argument("--coe2", default="data/coe2_data.json", help="Path to fetched CoE2 poec_data.json")
    a.add_argument("--ilvl", type=int, default=82)
    a.add_argument("--out", default="data/slot_pool.json")
    a.add_argument("--list", action="store_true", help="List available PoE 2 base classes")
    a.set_defaults(fn=cmd_ingest_slot)

    a = sub.add_parser("markov", help="Solve an explicit absorbing Markov chain recipe analytically + stop counterfactuals")
    a.add_argument("chain", help="Markov chain JSON file (e.g. chains/attack_ring_markov.json)")
    a.add_argument("--div-ex", type=float, default=FALLBACK_PRICES["Divine Orb"], help="Exalted Orbs per Divine Orb")
    _add_recovery_flags(a)
    a.set_defaults(fn=cmd_markov)

    a = sub.add_parser("stops", help="Analyze stop-and-sell counterfactuals at every gate of a profit-craft funnel")
    a.add_argument("recipe")
    a.add_argument("--n", type=int, default=15000)
    a.add_argument("--seed", type=int, default=42)
    a.add_argument("--prices", help="Override prices JSON")
    _add_recovery_flags(a)
    a.set_defaults(fn=cmd_stops)

    args = ap.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
