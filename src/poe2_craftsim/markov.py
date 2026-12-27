"""Exact Absorbing Markov Chain (Q, R) solver & stop-point counterfactual analyzer.

Ported from poe2-crafting-calculator's linalg.js + markov.js + stop-point
counterfactual engine into pure Python stdlib.

Math (Kemeny & Snell, Finite Markov Chains, ch. 3):
    P = | Q  R |    Q: transient -> transient (t x t)
        | 0  I |    R: transient -> absorbing (t x a)

    Fundamental matrix:       N = (I - Q)^(-1)
    Absorption probabilities: B = N * R
    Expected currency cost:   E[cost]   = N * c
    Expected sale reward:     E[reward] = B * v
    Expected profit (EV):     EV        = E[reward] - E[cost]

Stop-point counterfactuals:
    For every transient state s with an optional early-sale value `stop_value[s]`,
    we compare:
      1) Local continuation EV:   EV_continue(s)  vs  stop_value(s)
      2) Global recipe EV impact: re-solve the chain with s converted into an
         absorbing `STOP_SELL` state so you see the exact net EV gain/loss of
         stopping & selling early at s rather than continuing the recipe!
"""
from __future__ import annotations

import os
import random
from typing import Any

from .estimates import divine_price
from .model import Pool, Valuer, effective_bailout_value, load_json
from .ops import Crafter
from .sim import load_prices, resolve_path


# --- Minimal zero-dependency dense linear algebra ----------------------------
def identity_matrix(n: int) -> list[list[float]]:
    return [[1.0 if i == j else 0.0 for j in range(n)] for i in range(n)]


def subtract_matrix(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    return [[a[i][j] - b[i][j] for j in range(len(a[i]))] for i in range(len(a))]


def multiply_matrix(a: list[list[float]], b: list[list[float]]) -> list[list[float]]:
    m = len(a)
    k = len(b)
    n = len(b[0]) if k > 0 else 0
    c = [[0.0] * n for _ in range(m)]
    for i in range(m):
        for p in range(k):
            aip = a[i][p]
            if aip == 0.0:
                continue
            bp = b[p]
            ci = c[i]
            for j in range(n):
                ci[j] += aip * bp[j]
    return c


def multiply_vec(a: list[list[float]], v: list[float]) -> list[float]:
    return [sum(row[j] * v[j] for j in range(len(row))) for row in a]


def invert_matrix(m: list[list[float]], tol: float = 1e-12) -> list[list[float]]:
    """Invert a square matrix via Gauss-Jordan elimination with partial pivoting."""
    n = len(m)
    if n == 0:
        return []
    aug = [list(map(float, m[i])) + [1.0 if i == j else 0.0 for j in range(n)] for i in range(n)]
    for i in range(n):
        pivot = max(range(i, n), key=lambda r: abs(aug[r][i]))
        if abs(aug[pivot][i]) < tol:
            raise ValueError(f"Matrix is singular or near-singular at column {i}")
        if pivot != i:
            aug[i], aug[pivot] = aug[pivot], aug[i]
        piv = aug[i][i]
        row_i = aug[i]
        for j in range(2 * n):
            row_i[j] /= piv
        for k in range(n):
            if k == i:
                continue
            f = aug[k][i]
            if f == 0.0:
                continue
            row_k = aug[k]
            for j in range(2 * n):
                row_k[j] -= f * row_i[j]
    return [row[n:] for row in aug]


# --- Exact Absorbing Markov Chain Solver -------------------------------------
def solve_absorbing_chain(
    Q: list[list[float]],
    R: list[list[float]],
    cost: list[float],
    value_at_absorbing: list[float],
) -> dict[str, Any]:
    """Closed-form solution for an absorbing Markov chain."""
    t = len(Q)
    if t == 0:
        return {"N": [], "B": [], "expected_cost": [], "reward": [], "ev": []}
    I = identity_matrix(t)
    N = invert_matrix(subtract_matrix(I, Q))
    B = multiply_matrix(N, R)
    expected_cost = multiply_vec(N, cost)
    reward = multiply_vec(B, value_at_absorbing)
    ev = [reward[i] - expected_cost[i] for i in range(t)]
    return {
        "N": N,
        "B": B,
        "expected_cost": expected_cost,
        "reward": reward,
        "ev": ev,
    }


def evaluate_markov_recipe(
    recipe: dict[str, Any],
    recycle_3_to_1: bool | None = None,
    bailout_value: float | None = None,
    partial_hit_resale: dict[str, float] | float | None = None,
    corrupted: bool | None = None,
) -> dict[str, Any]:
    """Evaluate a state-machine crafting recipe JSON analytically (zero sampling noise).

    Recipe schema:
    {
      "name": "Retry until hit",
      "transient_states": ["A", "B"],
      "absorbing_states": ["WIN", "BRICK"],
      "start_state": "A",
      "base_cost": 45,
      "recycle_3_to_1": false,          # optional: 3-to-1 Reforging Bench recovery on non-corrupted bricks
      "bailout_value": 0.0,             # optional: off-meta resale floor on bricked states
      "partial_hit_resale": {},         # optional: {state: resale_ex} or scalar for brick/mid states
      "corrupted": false,               # optional: corrupted items cannot use 3-to-1 Reforging Bench
      "brick_states": ["BRICK"],        # optional: explicit list of brick absorbing states
      "corrupted_states": [],           # optional: explicit list of corrupted absorbing states
      "policy": {
        "A": {"action": "Exalt", "cost": 10, "outcomes": [{"target": "B", "p": 0.3}, {"target": "BRICK", "p": 0.7}]},
        "B": {"action": "Collarbone", "cost": 75, "outcomes": [{"target": "WIN", "p": 0.4}, {"target": "B", "p": 0.6}]}
      },
      "value": {"WIN": 1200, "BRICK": 10},
      "stop_value": {"A": 40, "B": 350}
    }
    """
    t_states: list[str] = list(recipe["transient_states"])
    a_states: list[str] = list(recipe["absorbing_states"])
    start = recipe["start_state"]
    base_cost = float(recipe.get("base_cost", 0.0))
    policy = recipe["policy"]
    values = recipe.get("value", {})
    stop_values = recipe.get("stop_value", {})

    use_recycle = bool(recipe.get("recycle_3_to_1", False)) if recycle_3_to_1 is None else bool(recycle_3_to_1)
    is_corrupted = bool(recipe.get("corrupted", False)) if corrupted is None else bool(corrupted)
    base_bailout = float(recipe.get("bailout_value", 0.0)) if bailout_value is None else float(bailout_value)
    phr_spec = recipe.get("partial_hit_resale") if partial_hit_resale is None else partial_hit_resale
    if base_bailout < 0.0:
        raise ValueError(f"bailout_value must be non-negative, got {base_bailout!r}")
    explicit_bricks = set(recipe.get("brick_states", ()))
    corrupted_states = set(recipe.get("corrupted_states", ()))

    t_idx = {s: i for i, s in enumerate(t_states)}
    a_idx = {s: i for i, s in enumerate(a_states)}
    t = len(t_states)
    a = len(a_states)

    Q = [[0.0] * t for _ in range(t)]
    R = [[0.0] * a for _ in range(t)]
    cost = [0.0] * t

    for i, s in enumerate(t_states):
        pol = policy[s]
        cost[i] = float(pol["cost"])
        p_sum = 0.0
        for out in pol["outcomes"]:
            p = float(out.get("p", out.get("probability", 0.0)))
            p_sum += p
            tgt = out["target"]
            if tgt in t_idx:
                Q[i][t_idx[tgt]] += p
            elif tgt in a_idx:
                R[i][a_idx[tgt]] += p
            else:
                raise ValueError(f"Unknown target state {tgt!r} from {s!r}")
        if abs(p_sum - 1.0) > 1e-5:
            raise ValueError(f"Outcome probabilities for state {s!r} sum to {p_sum:.6f}, expected 1.0")

    val_vec: list[float] = []
    for s in a_states:
        orig_v = float(values.get(s, 0.0))
        low_s = s.lower()
        is_brick = (
            (s in explicit_bricks)
            if explicit_bricks
            else any(k in low_s for k in ("brick", "fail", "loss", "miss"))
        )
        s_corrupted = is_corrupted or (s in corrupted_states) or ("corrupt" in low_s)
        if isinstance(phr_spec, dict):
            s_phr = float(phr_spec.get(s, 0.0))
        elif phr_spec is not None:
            is_partial = is_brick or any(k in low_s for k in ("mid", "partial", "salvage"))
            s_phr = float(phr_spec) if is_partial else 0.0
        else:
            s_phr = 0.0
        if s_phr < 0.0:
            raise ValueError(f"partial_hit_resale must be non-negative, got {s_phr!r}")

        if is_brick:
            recovery = effective_bailout_value(
                base_cost,
                bailout_value=base_bailout,
                recycle_3_to_1=use_recycle,
                corrupted=s_corrupted,
                partial_hit_resale=s_phr,
            )
            eff_v = max(orig_v, recovery)
        elif s_phr > 0.0:
            eff_v = max(orig_v, s_phr)
        else:
            eff_v = orig_v
        val_vec.append(eff_v)

    sol = solve_absorbing_chain(Q, R, cost, val_vec)
    s0 = t_idx[start]

    baseline_cost = base_cost + sol["expected_cost"][s0]
    baseline_reward = sol["reward"][s0]
    baseline_ev = baseline_reward - baseline_cost

    # Exact stop-point counterfactuals for every transient state with a stop_value
    counterfactuals = []
    for i, s in enumerate(t_states):
        if s not in stop_values:
            continue
        sv = float(stop_values[s])
        cont_ev = sol["ev"][i]
        local_delta = sv - cont_ev

        # Re-solve exact chain with state `s` converted to an absorbing STOP_SELL state
        if s == start:
            global_if_stop = sv - base_cost
        else:
            rem_t = [st for st in t_states if st != s]
            rem_idx = {st: k for k, st in enumerate(rem_t)}
            rem_a = a_states + [f"STOP@{s}"]
            rem_a_idx = {st: k for k, st in enumerate(rem_a)}
            nt = len(rem_t)
            na = len(rem_a)
            Q2 = [[0.0] * nt for _ in range(nt)]
            R2 = [[0.0] * na for _ in range(nt)]
            c2 = [0.0] * nt
            for k, st in enumerate(rem_t):
                pol = policy[st]
                c2[k] = float(pol["cost"])
                for out in pol["outcomes"]:
                    p = float(out.get("p", out.get("probability", 0.0)))
                    tgt = out["target"]
                    if tgt == s:
                        R2[k][rem_a_idx[f"STOP@{s}"]] += p
                    elif tgt in rem_idx:
                        Q2[k][rem_idx[tgt]] += p
                    else:
                        R2[k][rem_a_idx[tgt]] += p
            v2 = val_vec + [sv]
            sol2 = solve_absorbing_chain(Q2, R2, c2, v2)
            s0_new = rem_idx[start]
            global_if_stop = sol2["ev"][s0_new] - base_cost

        counterfactuals.append({
            "state": s,
            "expected_visits": sol["N"][s0][i],
            "continue_ev": cont_ev,
            "stop_sell_value": sv,
            "local_delta": local_delta,
            "global_ev_if_stop": global_if_stop,
            "global_delta": global_if_stop - baseline_ev,
            "recommendation": "STOP & SELL" if local_delta > 1e-6 else "CONTINUE",
        })

    return {
        "name": recipe.get("name", "Markov Recipe"),
        "expected_cost": baseline_cost,
        "expected_reward": baseline_reward,
        "expected_value": baseline_ev,
        "recycle_3_to_1": use_recycle,
        "bailout_value": base_bailout,
        "corrupted": is_corrupted,
        "effective_absorbing_values": {a_states[k]: val_vec[k] for k in range(a)},
        "absorption_probabilities": {a_states[k]: sol["B"][s0][k] for k in range(a)},
        "expected_visits": {t_states[j]: sol["N"][s0][j] for j in range(t)},
        "state_continue_ev": {t_states[j]: sol["ev"][j] for j in range(t)},
        "stop_counterfactuals": counterfactuals,
    }


def analyze_funnel_stops(
    recipe_path: str,
    root_dir: str,
    n: int = 15000,
    seed: int = 42,
    prices_override_path: str | None = None,
    recycle_3_to_1: bool | None = None,
    bailout_value: float | None = None,
    partial_hit_resale: float | None = None,
) -> dict[str, Any]:
    """Compute stop-and-sell counterfactuals at every named `gate` of a profit-craft funnel.

    For every gate where items pass and continue to the next stage, records BOTH:
      - Immediate sell value AT the gate (`floor` and `patient`)
      - Actual continuation net value after finishing the remaining steps
        (`final_sale - remaining_cost_after_gate`)
    This immediately exposes whether pushing past Gate #1 / Gate #2 adds or
    destroys EV!
    """
    dirs = [os.getcwd(), root_dir, os.path.dirname(os.path.abspath(recipe_path))]
    recipe = load_json(resolve_path(recipe_path, dirs))
    pool = Pool(load_json(resolve_path(recipe.get("pool", "data/ring_pool.json"), dirs)))
    valuer = Valuer(load_json(resolve_path(recipe.get("values", "data/values_attack_ring_day3.json"), dirs)))
    prices = load_prices(root_dir, recipe, prices_override_path)
    div = divine_price(prices)
    rng = random.Random(seed)
    cr = Crafter(recipe, pool, valuer, prices, rng=rng)
    use_recycle = bool(recipe.get("recycle_3_to_1", False)) if recycle_3_to_1 is None else bool(recycle_3_to_1)
    base_bailout = float(recipe.get("bailout_value", 0.0)) if bailout_value is None else float(bailout_value)
    phr = float(recipe.get("partial_hit_resale", 0.0)) if partial_hit_resale is None else float(partial_hit_resale)
    base_cost = float(recipe.get("start", {}).get("cost", 0.0))
    has_recovery = use_recycle or base_bailout > 0.0 or phr > 0.0

    steps = recipe.get("steps", [])
    gate_stats: dict[str, dict[str, Any]] = {}

    for _ in range(n):
        it = cr.start()
        snapshots: list[tuple[str, float, float, float]] = []  # (gate_name, cost_so_far, imm_floor, imm_pat)
        stopped = False
        for st in steps:
            if "when" in st and st["op"] not in ("stop_if", "abort_if", "branch"):
                from .model import evaluate_expr
                if not evaluate_expr(st["when"], it.features()):
                    continue
            fn = getattr(cr, "op_" + st["op"], None)
            if not fn:
                raise SystemExit(f"unknown op {st['op']!r}")
            until = st.get("until")
            reps = int(st.get("times", 1)) if not until else int(st.get("max_reps", 50))
            for _r in range(reps):
                if until:
                    from .model import evaluate_expr
                    if evaluate_expr(until, it.features()):
                        break
                res = fn(it, st)
                if res == "STOP":
                    stopped = True
                    break
                if res is False:
                    break
            if stopped:
                break
            if st["op"] == "gate":
                gname = st.get("name", "gate")
                ifl, ipa, _ = valuer.value(it)
                snapshots.append((gname, it.cost, ifl, ipa))

        final_fl, final_pa, _ = valuer.value(it)
        if has_recovery:
            rec = effective_bailout_value(
                base_cost,
                bailout_value=base_bailout,
                recycle_3_to_1=use_recycle,
                corrupted=bool(it.corrupted),
                partial_hit_resale=phr,
            )
            final_fl = max(final_fl, rec)
            final_pa = max(final_pa, rec)
        final_cost = it.cost

        for gname, cost_at_gate, ifl, ipa in snapshots:
            d = gate_stats.setdefault(gname, {
                "passed": 0,
                "imm_floor": 0.0,
                "imm_patient": 0.0,
                "rem_cost": 0.0,
                "cont_floor": 0.0,
                "cont_patient": 0.0,
            })
            rem = final_cost - cost_at_gate
            d["passed"] += 1
            d["imm_floor"] += ifl
            d["imm_patient"] += ipa
            d["rem_cost"] += rem
            d["cont_floor"] += (final_fl - rem)
            d["cont_patient"] += (final_pa - rem)

    rows = []
    for gname, d in gate_stats.items():
        k = d["passed"] or 1
        imm_f = d["imm_floor"] / k
        imm_p = d["imm_patient"] / k
        cont_f = d["cont_floor"] / k
        cont_p = d["cont_patient"] / k
        rows.append({
            "gate": gname,
            "pass_rate": d["passed"] / n,
            "avg_rem_cost": d["rem_cost"] / k,
            "stop_floor": imm_f,
            "continue_floor": cont_f,
            "delta_continue_floor": cont_f - imm_f,
            "stop_patient": imm_p,
            "continue_patient": cont_p,
            "delta_continue_patient": cont_p - imm_p,
            "verdict_floor": "CONTINUE" if cont_f > imm_f else "STOP & SELL",
            "verdict_patient": "CONTINUE" if cont_p > imm_p else "STOP & SELL",
        })

    return {
        "name": recipe.get("name", os.path.basename(recipe_path)),
        "n": n,
        "div_ex": div,
        "gates": rows,
        "estimates": sorted(cr.estimates),
        "missing_prices": sorted(cr.price_list.missing),
    }
