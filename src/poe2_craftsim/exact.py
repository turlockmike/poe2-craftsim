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

The code lives in `odds`, `next_action`, `sweetspot` and `mdp`; this module keeps the
original `poe2_craftsim.exact` import path working.
"""
from .mdp import solve_mdp
from .next_action import compare_next_actions
from .odds import (
    TargetMod,
    compute_block_summary,
    confidence_tries,
    exact_add_distribution,
    exact_desecrate_hit_prob,
    exact_double_exalt_hit_prob,
)
from .sweetspot import find_ilvl_sweetspot

__all__ = [
    "TargetMod",
    "compare_next_actions",
    "compute_block_summary",
    "confidence_tries",
    "exact_add_distribution",
    "exact_desecrate_hit_prob",
    "exact_double_exalt_hit_prob",
    "find_ilvl_sweetspot",
    "solve_mdp",
]
