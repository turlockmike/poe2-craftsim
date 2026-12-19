"""poe2-craftsim: Exact Path of Exile 2 (1.0) single-craft MDP optimizer
and profit-craft Monte Carlo batch funnel simulator.
"""
from .coe2 import Coe2Database, fetch_coe2_data, load_coe2_file, parse_coe2_json
from .exact import (
    TargetMod,
    compare_next_actions,
    compute_block_summary,
    confidence_tries,
    exact_add_distribution,
    exact_desecrate_hit_prob,
    exact_double_exalt_hit_prob,
    find_ilvl_sweetspot,
    solve_mdp,
)
from .markov import analyze_funnel_stops, evaluate_markov_recipe, solve_absorbing_chain
from .model import (
    CURRENCY_MIN_ILVL,
    DEFAULT_LICH_WEIGHT,
    GNAWED_BONE_MAX_ILVL,
    Item,
    Mod,
    Pool,
    Valuer,
    catalyst_expected_gain,
    catalyst_factor,
    catalyst_gain,
    catalyst_scaled,
    evaluate_expr,
    load_json,
    parse_item_text,
)
from .ops import Crafter
from .poe2db import load_poe2db_pool, poe2db_slot_to_pool_dict
from .prices import fetch_ninja_prices
from .sim import load_prices, run_sensitivity, simulate

__version__ = "0.3.0"

__all__ = [
    "__version__",
    "CURRENCY_MIN_ILVL",
    "DEFAULT_LICH_WEIGHT",
    "GNAWED_BONE_MAX_ILVL",
    "Coe2Database",
    "fetch_coe2_data",
    "load_coe2_file",
    "parse_coe2_json",
    "solve_absorbing_chain",
    "evaluate_markov_recipe",
    "analyze_funnel_stops",
    "Item",
    "Mod",
    "Pool",
    "TargetMod",
    "Valuer",
    "Crafter",
    "load_poe2db_pool",
    "poe2db_slot_to_pool_dict",
    "catalyst_expected_gain",
    "catalyst_factor",
    "catalyst_gain",
    "catalyst_scaled",
    "evaluate_expr",
    "load_json",
    "parse_item_text",
    "confidence_tries",
    "exact_add_distribution",
    "exact_desecrate_hit_prob",
    "exact_double_exalt_hit_prob",
    "compute_block_summary",
    "compare_next_actions",
    "find_ilvl_sweetspot",
    "solve_mdp",
    "fetch_ninja_prices",
    "load_prices",
    "simulate",
    "run_sensitivity",
]
